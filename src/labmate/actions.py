"""V0.2 工具集。用装饰器注册受信任实现，工具参数无磁盘路径。"""

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from .analysis import coverage, detect, extract, fft_facts, new_fact
from .domain import SessionState, Source
from .draft import Sentence, draft, validate
from .knowledge import Library
from .models import Question, Schema, Status, Text
from .registry import Registry, Tool, ToolError
from .tools import FFT, Empty
from .tools import calculate_fft_spacing as spacing

TOOLS = []


def tool(description, params, terminal=False):
    def register(fn):
        read = fn.__name__ in ("inspect_code", "read_evidence")
        TOOLS.append(
            Tool(
                fn.__name__,
                description,
                params,
                fn,
                terminal,
                effect="read" if read else "state",
                retries=int(read),
            )
        )
        return fn

    return register


def registry():
    reg = Registry()
    for definition in TOOLS:
        reg.register(definition)
    return reg


@dataclass
class Workspace:
    state: SessionState
    library: Library
    vision: object = None

    def collect(self, items):
        changed = any(ev.evidence_id not in self.state.evidence for ev in items)
        if changed:
            self.state.checked = False
            self.state.cited = False
            self.state.draft = []
        self.state.evidence.update({ev.evidence_id: ev for ev in items})
        return [e.model_dump(mode="json") for e in items]


class Search(Schema):
    query: Text
    top_k: int = Field(5, ge=1, le=12)
    source_type: Source | None = None


class Slice(Schema):
    document_id: Text
    offset: int = Field(0, ge=0, le=400)
    limit: int = Field(5, ge=1, le=10)


class EvidenceRequest(Slice):
    document_id: Text | None = None
    evidence_id: Text | None = None


class ImageRequest(Schema):
    document_id: Text
    asset: int = Field(0, ge=0, le=11)


class Calc(FFT):
    evidence_ids: list[Text] = Field(min_length=1, max_length=50)


class Requested(Schema):
    description: Text
    source_reference: Text
    required_evidence: list[
        Literal[
            "experiment_result",
            "source_code",
            "calculated_result",
            "answer",
            "screenshot",
            "experiment_guide",
            "historical_report",
            "data",
        ]
    ] = Field(min_length=1)
    output_section: Text


class RequirementRequest(Schema):
    additional: list[Requested] = Field(default_factory=list, max_length=50)


class Difference(Schema):
    description: Text
    evidence_ids: list[Text] = Field(min_length=2, max_length=10)
    question: Text


class Differences(Schema):
    additional: list[Difference] = Field(default_factory=list, max_length=12)


class Chapter(Schema):
    section: Text
    objective: Text
    lines: list[Sentence] = Field(min_length=1, max_length=15)


class Draft(Schema):
    chapters: list[Chapter] = Field(default_factory=list, max_length=16)
    additions: list[Sentence] = Field(default_factory=list, max_length=60)


class Citations(Schema):
    lines: list[Sentence] = Field(default_factory=list, max_length=60)


@tool("列出本次目录中的材料、解析状态、片段数和图片数。", Empty)
def list_materials(ctx, _):
    ctx.state.phase = "listed"
    return {"documents": ctx.library.listing()}


@tool("检索个人规则、指定课程与本实验。返回实际命中证据，历史不得证明本次结果。", Search)
def search_knowledge(ctx, p):
    hits = ctx.library.search(p.query, p.top_k, p.source_type)
    ctx.state.searched = True
    ctx.state.retrieval_mode = ctx.library.mode
    return {"mode": ctx.library.mode, "evidence": ctx.collect(hits), "warning": ctx.library.warning}


def read(ctx, p):
    doc = ctx.library.docs.get(p.document_id)
    if not doc:
        raise ToolError("unknown_document")
    ids = ctx.library.by_doc[p.document_id]
    block = ids[p.offset : p.offset + p.limit]
    end = p.offset + len(block)
    marker = f"{p.document_id}:{p.offset}"
    if marker not in ctx.state.reviewed:
        ctx.state.reviewed.append(marker)
    return {
        "parse_status": doc.parse_status,
        "evidence": ctx.collect([ctx.library.parts[k] for k in block]),
        "next_offset": end if end < len(ids) else None,
    }


@tool(
    "按 document_id 分页读取，或用 evidence_id 重读一条已获得的完整证据。两者选一。",
    EvidenceRequest,
)
def read_evidence(ctx, p):
    if bool(p.evidence_id) == bool(p.document_id):
        raise ToolError("choose_one_identifier")
    if p.evidence_id:
        ev = ctx.state.evidence.get(p.evidence_id)
        if not ev or p.evidence_id in ctx.state.stale_ids:
            raise ToolError("invalid_evidence_id")
        return {"evidence": ctx.collect([ev]), "next_offset": None}
    return read(ctx, p)


@tool("静态提取代码片段、函数名、参数赋值及控制语句。禁止执行程序。", Slice)
def inspect_code(ctx, p):
    doc = ctx.library.docs.get(p.document_id)
    if not doc or doc.source_type != "source_code":
        raise ToolError("not_source_code")
    result = read(ctx, p)
    code = "\n".join(e["content"] for e in result["evidence"])
    result["functions"] = re.findall(
        r"(?m)^(?:def\s+|function\s+(?:\w+\s*=\s*)?|(?:static\s+)?\w+\s+)(\w+)\s*\(", code
    )[:30]
    result["statements"] = [
        line.strip()[:180]
        for line in code.splitlines()
        if re.search(r"=|while|for\s*\(|if\s*\(|toggle|fft\s*\(", line, re.I)
    ][:25]
    return result


@tool("提取原图、内嵌图或关键帧。仅授权视觉服务后分析当前单帧。", ImageRequest)
def inspect_image(ctx, p):
    ev = next(
        (
            e
            for e in ctx.library.parts.values()
            if e.document_id == p.document_id and e.metadata.get("asset") == p.asset
        ),
        None,
    )
    if not ev:
        raise ToolError("unknown_asset")
    result = {"evidence": ctx.collect([ev]), "parse_status": "partial"}
    if ctx.vision:
        name, _, raw = ctx.library.image(p.document_id, p.asset)
        answer = ctx.vision.inspect(raw)
        derived = new_fact(
            ctx.state, "model_inference", answer, "vision", [ev.evidence_id], {"asset_name": name}
        )
        result["evidence"] += ctx.collect([derived])
        result["analysis"] = "single_frame"
    else:
        result["analysis"] = "vision_not_enabled"
    return result


@tool(
    "提取要求和计划，按证据检查完成情况。可补充在已读教师要求或用户说明中定位的任务。",
    RequirementRequest,
)
def check_requirements(ctx, p):
    s = ctx.state
    extract(s, ctx.library.course, p.additional)
    coverage(s)
    s.phase = "requirements"
    s.draft = []
    return {
        "requirements": [r.model_dump() for r in s.task_requirements],
        "writing_plan": [
            {
                "section": r.output_section,
                "requirement": r.description,
                "sources": r.linked_evidence,
            }
            for r in s.task_requirements
        ],
        "questions": s.missing_information,
    }


@tool("检测代码与记录、语言和参数的冲突，可补充至少两个来源支持的冲突。", Differences)
def check_conflicts(ctx, p):
    s = ctx.state
    detect(s, ctx.library.course, p.additional)
    if s.task_requirements:
        coverage(s)
    s.phase = "conflicts"
    s.draft = []
    return {
        "conflicts": [c.model_dump() for c in s.conflicts],
        "fft_parameters": fft_facts(s.evidence.values()),
    }


@tool("计算 Δf=fs/Nfft，需要引用确实包含这些参数的源材料，冲突时先澄清。", Calc)
def calculate_fft_spacing(ctx, p):
    s = ctx.state
    if any(k not in s.evidence for k in p.evidence_ids):
        raise ToolError("invalid_evidence_id")
    facts = fft_facts([s.evidence[k] for k in p.evidence_ids])
    if facts["fft_points"] != p.fft_points or facts["sample_rate_hz"] != p.sample_rate_hz:
        raise ToolError("unsupported_fft_inputs")
    if any(c.kind == "fft" for c in s.conflicts):
        raise ToolError("conflicting_fft_inputs")
    value = spacing(ctx, FFT(sample_rate_hz=p.sample_rate_hz, fft_points=p.fft_points))
    ev = new_fact(
        s,
        "calculated_result",
        f"Δf = {p.sample_rate_hz:g} / {p.fft_points} = {value['spacing_hz']:.9g} Hz。",
        "calculate_fft_spacing",
        p.evidence_ids,
        value,
    )
    s.draft = []
    coverage(s)
    return {"evidence": [ev.model_dump()], **value}


@tool("根据当前证据生成部分或完整草稿，补充可溯源的文字，实测必须逐字引用记录。", Draft, True)
def generate_draft(ctx, p):
    s = ctx.state
    if not s.checked or not s.task_requirements or s.phase != "conflicts":
        raise ToolError("check_requirements_and_conflicts_first")
    extras = list(p.additions)
    for chapter in p.chapters:
        if any(line.section != chapter.section for line in chapter.lines):
            raise ToolError("chapter_mismatch")
        extras.extend(chapter.lines)
    if len(extras) > 100:
        raise ToolError("too_many_sentences")
    draft(s, ctx.library.course, extras)
    return {"draft": s.draft, "questions": s.missing_information}


@tool(
    "空参数校验当前草稿。无缺项则完成，有缺项则继续提问。传入 lines 仅试验校验。", Citations, True
)
def validate_citations(ctx, p):
    s = ctx.state
    refs = validate(s, [e.model_dump() for e in p.lines] if p.lines else s.draft)
    if not p.lines:
        s.cited = True
        if not s.missing_information and not s.pending_requirements:
            s.task_status = Status.COMPLETED
    return {"valid_ids": refs, "questions": s.missing_information}


@tool("确有关键缺项时合并提问，保留已完成的部分并暂停。", Question, True)
def ask_user(ctx, p):
    s = ctx.state
    if s.evidence and (not s.draft or not s.cited):
        raise ToolError("preserve_and_validate_partial_draft_first")
    if s.task_requirements and not s.missing_information:
        raise ToolError("no_pending_question")
    s.pending_question = p.question
    s.task_status = Status.WAITING
    return {"question": p.question}
