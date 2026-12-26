"""在原文定位范围内切分。父子策略用短片段召回，以可回读的父片段作为证据。"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Unit:
    evidence_id: str
    text: str
    start: int
    end: int


def intervals(text, limit, recursive):
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if recursive and end < len(text):
            for mark in ("\n\n", "\n", "。", "；", "，", " "):
                idx = text.rfind(mark, start + limit // 2, end)
                if idx >= 0:
                    end = idx + len(mark)
                    break
        yield start, end
        start = end


def units(ev, strategy):
    text = ev.content
    if "asset" in ev.metadata or ev.metadata.get("ocr"):
        yield Unit(ev.evidence_id, text, 0, len(text))
        return
    if strategy == "structure":
        # 代码原有函数边界由解析器标注，题号与数学公式所在小节保留标题。
        offsets = [
            0,
            *[
                m.start()
                for m in re.finditer(
                    r"(?m)^(?:#{1,6}\s|(?:实验|步骤|思考题|习题|问题)[一二三四五六七八九十\d]+)",
                    text,
                )
                if m.start() > 0
            ],
            len(text),
        ]
        for a, b in zip(offsets, offsets[1:], strict=False):
            for start, end in intervals(text[a:b], 440, True):
                yield Unit(ev.evidence_id, text[a + start : a + end], a + start, a + end)
        return
    for start, end in intervals(
        text, 128 if strategy == "parent_child" else 256, strategy != "fixed"
    ):
        yield Unit(ev.evidence_id, text[start:end], start, end)


def queries(query, rewrite, multi):
    """保留原始查询供复查。领域词典扩写完全在本地执行。"""
    extra = []
    if rewrite or multi:
        for words in [
            "预分频 PSC prescaler",
            "自动重装 ARR",
            "翻转 toggle 闪烁",
            "串口 USART UART",
            "定时器 TIM timer",
            "傅里叶 FFT 频谱",
            "采样率 采样频率 fs",
            "分辨率 频率间隔 Δf",
            "深度优先 DFS",
            "广度优先 BFS",
            "队列 FIFO",
            "栈 LIFO",
            "链表 指针 linked",
        ]:
            if any(
                re.search(
                    r"(?<![a-z0-9_])" + word + r"(?![a-z0-9_])" if word.isascii() else word,
                    query,
                    re.I,
                )
                for word in words.split()
            ):
                extra.extend(w for w in words.split() if w.lower() not in query.lower())
    expanded = " ".join([query, *extra])
    variants = [expanded if rewrite else query]
    if multi:
        variants.extend([query, expanded, " ".join(extra)])
    return list(dict.fromkeys(q for q in variants if q.strip()))
