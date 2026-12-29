"""仅对可静态确定的局部表达式与显式记录做交叉核查，不执行材料。"""

import math
import re

_DURATION = re.compile(
    r"(?:每位|每比特|单比特|一位|位宽|1\s*bit)(?:的)?(?:时长|时间|宽度|周期)?"
    r"\s*[=:：为是约]*\s*(\d+(?:\.\d+)?)\s*(微秒|毫秒|纳秒|秒|[uμµmn]?s\b)",
    re.I,
)
_UNIT = {"微秒": 1e-6, "毫秒": 1e-3, "纳秒": 1e-9, "秒": 1, "ms": 1e-3, "ns": 1e-9, "s": 1}


def baud_mismatch(code, record):
    rates = set(re.findall(r"\b(?:baud_?rate|baud)\s*=\s*(\d+)[ul]*\s*;", code, re.I))
    if len(rates) != 1:
        return
    rate = float(rates.pop())
    if not rate or not math.isfinite(rate):
        return
    for m in _DURATION.finditer(record):
        seconds = float(m[1]) * _UNIT.get(m[2].lower(), 1e-6)
        if seconds and math.isfinite(seconds) and not math.isclose(1 / seconds, rate, rel_tol=0.05):
            return f"串口配置为 {rate:g} 波特，每位时长折算约为 {1 / seconds:.5g} 波特。"
    decoded = re.search(
        r"(?:解码速率|实测波特率)\s*[为是=:：约]*\s*(\d+(?:\.\d+)?)\s*([kK]?)", record
    )
    if decoded:
        value = float(decoded[1]) * (1000 if decoded[2] else 1)
        if value and not math.isclose(value, rate, rel_tol=0.05):
            return f"串口配置为 {rate:g} 波特，解码记录为 {value:g} 波特。"


def alias_mismatch(code, record):
    # 只处理一次直接等距抽取，原信号峰值、双边谱和多级变采样另行分析。
    peak = re.search(
        r"(?:抽取|降采样)后[^。；\n]{0,18}单边(?:频谱|谱)[^。；\n]{0,10}主峰\s*[为是=:：约]*\s*(\d+(?:\.\d+)?)\s*(k?Hz)\b",
        record,
        re.I,
    )
    if not peak or re.search(r"\b(?:resample|decimate|downsample|upsample)\s*\(", code, re.I):
        return
    rates = list(re.finditer(r"\b(?:fs|sample_rate)\s*=\s*(\d+(?:\.\d+)?)\s*;", code, re.I))
    strides = list(re.finditer(r"=\s*\w+\s*\(\s*\d+\s*:\s*(\d+)\s*:\s*end\s*\)", code, re.I))
    if len(rates) != 1 or len(strides) != 1 or rates[0].start() >= strides[0].start():
        return
    factor = float(strides[0][1])
    if factor <= 1:
        return
    limit = float(rates[0][1]) / (2 * factor)
    value = float(peak[1]) * (1000 if peak[2].lower() == "khz" else 1)
    if limit > 0 and value > limit and not math.isclose(value, limit):
        return f"按 {factor:g} 倍抽取后，单边谱上限为 {limit:g} Hz，记录主峰为 {value:g} Hz。"


def fifo_mismatch(code, record, guides):
    # 没有初态证据时只提出有条件的矛盾，不能断言程序一定错误。
    if not re.search("队列|入队", guides) or re.search("双端|优先队列|非空|已有元素", guides):
        return
    popped = re.search(
        r"(?:第一次|首次|首个)出队(?:的)?(?:元素|结果|值)?\s*[为是=:：]*\s*(-?\d+)(?![\d.])", record
    )
    if not popped:
        return
    prefix = re.split(r"\bdequeue\s*\(", code, maxsplit=1, flags=re.I)
    if len(prefix) != 2 or re.search(r"\b(?:if|for|while|reset|clear)\b", prefix[0]):
        return
    ops = re.findall(r"\benqueue\s*\(\s*(-?\d{1,18})\s*\)", prefix[0], re.I)
    if not ops or len(ops) != len(re.findall(r"\benqueue\s*\(", prefix[0], re.I)):
        return
    if len(popped[1]) <= 19 and int(ops[0]) != int(popped[1]):
        return f"若普通队列初始为空，首次出队应为 {ops[0]}，记录为 {popped[1]}。"


def cross_check(code, actual, guides, flag):
    guide_text = "\n".join(e.content for e in guides)
    for source in code:
        clean = re.sub(
            r"/\*.*?\*/|//[^\n]*|%[^\n]*"
            if source.file_path.endswith(".m")
            else r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
            "",
            source.content,
            flags=re.S,
        )
        for result in actual:
            refs = [source.evidence_id, result.evidence_id]
            if message := baud_mismatch(clean, result.content):
                flag("baud", message, refs, "请核对串口波特率、时钟配置及测量的是单个位还是整帧。")
            if message := alias_mismatch(clean, result.content):
                flag("alias", message, refs, "请核对抽取后的采样率、频轴标注和主峰位置。")
            if message := fifo_mismatch(clean, result.content, guide_text):
                flag("fifo", message, refs, "请确认队列初态、入队与出队顺序及对应运行日志。")
