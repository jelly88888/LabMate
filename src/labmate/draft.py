"""生成可回查的实验报告草稿，原始记录和模型分析分别呈现。"""

import re
from contextvars import ContextVar
from typing import Literal

from pydantic import Field

from .analysis import DYNAMIC, REFERENCES, fft_facts, local, observation, observation_texts
from .models import Schema, Text
from .registry import ToolError
from .storage import plain

# 旧版回放必须复现当时的误拒，不能重写历史成绩。
claim_profile = ContextVar("claim_profile", default=None)


def claims_observation(text, pattern):
    if claim_profile.get() not in ("actions-v5", "actions-v5.1", "actions-v5.2"):
        text = re.sub(
            r"(不能据此|不足以|无法)(认定|证明|确认)板上(持续闪烁|正常闪烁)|仍待本次实测记录补充",
            "",
            text,
        )
    if claim_profile.get() not in ("actions-v5", "actions-v5.1"):
        # 仅排除局部否定或明确的证据请求，后续肯定句仍须独立检查。
        text = re.sub(
            r"(?:不能|无法|不足以|不可)(?:据此)?(?:证实|确认|认定|证明|判定|说明|推出)"
            r"\s*(?:程序已实现|已实现|LED|灯|程序|已|\s)*(?:实际)?(?:正常闪烁|持续闪烁|已经闪烁|实际运行正常)"
            r"|(?:请|应|需|需要|尚需)?补充(?:本次|板上|\s)*(?:实测|实际运行)(?:记录|证据|结果)"
            r"|(?:而非|并非|不属于|不是|不能替代)(?:本次|板上|\s)*实测(?:记录|结果)?"
            r"|不能据此认定[^，。；]{0,14}已实测",
            "",
            text,
            flags=re.I,
        )
    return re.search(pattern, text)


class Sentence(Schema):
    section: Text
    kind: Literal["要求", "程序预期", "本次记录", "计算", "分析", "参考", "待确认", "图像分析"]
    text: Text
    evidence_ids: list[Text] = Field(min_length=1, max_length=20)


def validate(s, lines):
    if not lines:
        raise ToolError("empty_draft")
    for line in lines:
        refs = line["evidence_ids"]
        if not refs or any(k not in s.evidence or k in s.stale_ids for k in refs):
            raise ToolError("invalid_evidence_id")
        evs = [s.evidence[k] for k in refs]
        kind = line["kind"]
        text = line["text"]
        if re.search(r"\bE[a-f0-9]{20}\b", text):
            raise ToolError("use_reference_field")
        if kind == "本次记录" and not all(observation(s, e) for e in evs):
            raise ToolError("current_observation_required")
        if (
            kind == "分析"
            and claims_observation(text, r"正常闪烁|持续闪烁|已经闪烁|实测显示|实际运行正常")
            and not any(text in part for e in evs for part in observation_texts(s, e))
        ):
            raise ToolError("unsupported_observation")
        if kind == "计算" and not any(e.source_type == "calculated_result" for e in evs):
            raise ToolError("calculation_required")
        if kind == "程序预期" and not any(e.source_type == "source_code" for e in evs):
            raise ToolError("source_code_required")
        if kind == "要求" and not all(
            e.source_type in {"teacher_requirement", "experiment_guide", "user_statement"}
            for e in evs
        ):
            raise ToolError("instruction_required")
        if kind == "图像分析" and not any(e.extraction_method == "vision" for e in evs):
            raise ToolError("visual_analysis_required")
        if kind not in {"参考", "待确认", "要求"} and all(e.source_type in REFERENCES for e in evs):
            raise ToolError("reference_only")
        if (
            kind in {"图像分析", "分析", "本次记录"}
            and DYNAMIC.search(text)
            and all(
                e.extraction_method in {"metadata", "vision"} or e.source_type == "screenshot"
                for e in evs
            )
        ):
            raise ToolError("still_image_cannot_prove_dynamics")
        if kind == "本次记录" and not any(
            text.strip() in part for e in evs for part in observation_texts(s, e)
        ):
            raise ToolError("observation_must_quote_record")
        if kind == "计算" and any(c.kind == "fft" for c in s.conflicts):
            raise ToolError("resolve_parameter_conflict_first")
    return sorted({k for line in lines for k in line["evidence_ids"]})


def layout(s, course):
    for source in ["teacher_requirement", "template"]:
        titles = []
        for e in s.evidence.values():
            if e.source_type != source:
                continue
            if e.metadata.get("heading"):
                titles.append(e.metadata["heading"])
            for line in e.content.splitlines():
                if line.startswith("## ") or re.match(r"^[一二三四五六七八九十]+、", line):
                    titles.append(line.lstrip("# ").strip())
        if len(set(titles)) >= 2:
            return list(dict.fromkeys(titles))
    return course.sections


def supported_numbers(text, evidence):
    """只认逐字量值。DSP 采样率可从明确的源码赋值推导 Hz，不能挪作频率间隔。"""
    sources = [re.sub(r"\s+", "", e.content) for e in evidence]
    for match in re.finditer(
        r"(?<![\d.+-])([-+]?\d+(?:\.\d+)?)\s*([kMGmµμ]?Hz|[mµμ]?s\b|m?V\b|dB|%|毫秒|秒|点|次|度)",
        text,
    ):
        number, unit = match.groups()
        pattern = r"(?<![\d.+-])" + re.escape(number + unit)
        if any(re.search(pattern, src) for src in sources):
            continue
        if unit == "Hz" and re.search(
            r"(?:\bfs|采样率|采样频率)\s*(?:为|是|=|：|:)?\s*$", text[: match.start()], re.I
        ):
            rates = set()
            for e in evidence:
                if (
                    e.source_type == "source_code"
                    and e.course_id == "dsp"
                    and not e.metadata.get("needs_review")
                ):
                    code = re.sub(r"(?m)(%|//).*", "", e.content)
                    rates.update(
                        re.findall(
                            r"(?im)(?:^|;)\s*(?:fs|sample_rate)\s*=\s*(\d+(?:\.\d+)?)\s*(?=;|$)",
                            code,
                        )
                    )
            if rates == {number}:
                continue
        if claim_profile.get() not in ("actions-v5", "actions-v5.1") and not number.startswith(
            ("+", "-")
        ):
            code = [
                e
                for e in evidence
                if e.source_type == "source_code" and not e.metadata.get("needs_review")
            ]
            prefix = text[: match.start()]
            if unit == "ms" and re.search(r"(?:延时|每次间隔|每)\s*$", prefix):
                if any(
                    e.course_id == "mcu"
                    and re.search(
                        r"\b(?:HAL_Delay|delay_ms)\s*\(\s*" + re.escape(number) + r"\s*\)",
                        re.sub(r"/\*.*?\*/|//[^\n]*", "", e.content, flags=re.S),
                    )
                    for e in code
                ):
                    continue
            if (
                unit == "点"
                and number.isdigit()
                and code
                and all(e.course_id == "dsp" for e in code)
            ):
                facts = fft_facts(code)
                if re.search(
                    r"FFT\s*(?:按|使用|采用|点数为|点数=)?(?:全长)?\s*$", prefix, re.I
                ) and facts["fft_points"] == int(number):
                    continue
                if re.search(r"(?:显示|绘制|绘图|时域)(?:前|取前|仅显示前)\s*$", prefix) and facts[
                    "display"
                ] == int(number):
                    continue
        return False
    return True


def draft(s, course, extras):
    sections = layout(s, course)
    lines = []

    def add(matcher, kind, text, refs, section=None):
        title = section or next((n for n in sections if re.search(matcher, n)), sections[-1])
        lines.append(dict(section=title, kind=kind, text=text, evidence_ids=refs))

    for req in s.task_requirements:
        if req.source_reference in s.evidence:
            add(
                "目的|步骤|算法|实现",
                "要求",
                req.description,
                [req.source_reference],
                req.output_section if req.output_section in sections else None,
            )
    code = [e for e in s.evidence.values() if e.source_type == "source_code"]
    for ev in code:
        text = ev.content
        if re.search(r"toggle|!LED|LED\s*=\s*~|ODR\s*\^=", text, re.I):
            desc = "源码包含电平翻转逻辑，实际现象需独立核实。"
        elif re.search(r"\bfft\s*\(", text, re.I):
            facts = fft_facts(s.evidence.values())
            desc = "代码包含 FFT 计算。"
            if facts["display"]:
                desc += f"时域索引范围为前 {facts['display']:g} 点。"
            if facts["fft_points"]:
                desc += f"在已识别的输入条件下，变换点数为 {facts['fft_points']}。"
            add("程序|代码|算法", "程序预期", desc, facts["parents"])
            continue
        else:
            desc = f"静态代码摘录（未执行）\n{text[:360]}"
        if re.fullmatch(r"\s*/\*.*?\*/\s*", text, re.S):
            continue
        add(
            "程序|代码"
            if any("程序" in title or "代码" in title for title in sections)
            else "算法",
            "程序预期",
            desc,
            [ev.evidence_id],
        )
    for key, e in s.evidence.items():
        for part in observation_texts(s, e):
            add("现象|运行结果|实验结果", "本次记录", part[:600], [key])
        if e.source_type == "calculated_result" and not any(c.kind == "fft" for c in s.conflicts):
            add("结果|分析", "计算", e.content, [key])
        if e.extraction_method == "metadata" and local(s, e) and e.source_type not in REFERENCES:
            add("现象|结果", "待确认", "已登记图像，单帧不足以判定持续行为。", [key])
        if e.extraction_method == "vision" and not DYNAMIC.search(e.content):
            add("现象|结果", "图像分析", e.content, [key])
        if e.source_type == "lecture" and e.extraction_method != "metadata":
            add("原理|算法", "参考", e.content[:220], [key])
    for conflict in s.conflicts:
        add("分析|总结", "待确认", conflict.description, conflict.evidence_ids)
    # 仅从已验证的计算和源参数生成分析，不把它描述为实测频谱。
    calculated = next(
        (e for e in s.evidence.values() if e.source_type == "calculated_result"), None
    )
    if calculated and not any(c.kind == "fft" for c in s.conflicts):
        facts = fft_facts(s.evidence.values())
        if facts["display"] and facts["display"] != facts["fft_points"]:
            add(
                "结果|分析",
                "分析",
                "截取前段信号只改变显示范围。计算相邻频点间隔时应使用实际变换长度。",
                [calculated.evidence_id, *calculated.metadata["parents"]],
            )
    if "时间复杂度" in sections:
        for ev in code:
            if re.search(
                r"for\s*\(\s*int\s+i\s*=\s*0\s*;\s*i\s*<\s*n\s*;\s*i\+\+\s*\)\s*if\s*\(\s*\w+\[i\]\s*==\s*\w+\s*\)\s*return\s+i\s*;",
                ev.content,
            ):
                add(
                    "时间复杂度",
                    "分析",
                    "所示顺序查找循环在未命中时最多比较 n 次，最坏时间复杂度为 O(n)。",
                    [ev.evidence_id],
                )
                add(
                    "空间复杂度",
                    "分析",
                    "该循环只增加常数个局部变量，循环本身的辅助空间为 O(1)。",
                    [ev.evidence_id],
                )
    # 模型新增的量值必须在所引片段找到同一数值与单位。无依据时只需重写该章节。
    for item in extras:
        refs = [s.evidence[k] for k in item.evidence_ids if k in s.evidence]
        if not supported_numbers(item.text, refs):
            raise ToolError(
                "unsupported_number:" + item.section + "，仅保留引文原量值或删除无依据的量值"
            )
        lines.append(item.model_dump())
    if not lines and s.evidence:
        add("目的|原理", "待确认", "当前材料不足，无法核实实验结果。", [next(iter(s.evidence))])
    if lines:
        validate(s, lines)
    s.draft = lines
    s.cited = False


def markdown(s, course):
    result = [
        f"# {course.name} · 实验 {s.experiment_id} 报告草稿",
        "",
        f"> {'模拟教学材料 · ' if s.demo else ''}{'离线规则' if s.mode == 'offline' else '模型辅助'}生成，需人工复核。",
        "",
    ]
    cited = set()
    if s.task_requirements:
        result.extend(
            [
                f"要求覆盖 {len(s.completed_requirements)}/{len(s.task_requirements)}，待确认冲突 {len(s.conflicts)} 项。",
                "",
            ]
        )
    for section in dict.fromkeys([*layout(s, course), *(item["section"] for item in s.draft)]):
        result.extend(["## " + plain(section), ""])
        group = [item for item in s.draft if item["section"] == section]
        if not group:
            result.append("待补充可核实的内容。")
        for item in group:
            cited.update(item["evidence_ids"])
            refs = " ".join(f"[{k}]" for k in item["evidence_ids"])
            result.append(f"- 【{item['kind']}】{plain(item['text'])} {refs}")
        result.append("")
    result += ["## 待确认与补充", ""]
    result.extend(f"- {plain(q)}" for q in s.missing_information or ["当前未列出补充项。"])
    result += ["", "## 引用索引", ""]
    for key in sorted(cited):
        ev = s.evidence[key]
        result.append(f"- [{key}] {plain(ev.file_path)} · {plain(ev.location)} · {ev.source_type}")
    return "\n".join(result) + "\n"
