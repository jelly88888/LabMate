"""内置工具不接受系统路径、命令或写入目标。"""

import re
from itertools import islice
from typing import Literal

from pydantic import Field

from .models import FileID, Question, Review, Schema, Status
from .registry import Context, Registry, Tool, ToolError


class Empty(Schema):
    pass


class Page(Schema):
    offset: int = Field(0, ge=0, le=100000, description="从 0 开始的片段偏移")
    limit: int = Field(4, ge=1, le=8)


class Read(Page):
    file_id: FileID


class Search(Page):
    keyword: str = Field(min_length=1, max_length=100)
    scope: Literal["task", "course", "both"] = "both"


class FFT(Schema):
    sample_rate_hz: float = Field(gt=0, le=1e12, allow_inf_nan=False)
    fft_points: int = Field(gt=0, le=10**12)


def list_files(ctx: Context, _: Empty) -> dict:
    return {"files": [item.model_dump() for item in ctx.state.available_files]}


def _page(ctx: Context, items, params: Page) -> dict:
    batch = list(islice(items, params.offset, params.offset + params.limit + 1))
    return {
        "evidence": [
            ctx.catalog.cite(ctx.state, fid, part).model_dump()
            for fid, part in batch[: params.limit]
        ],
        "next_offset": params.offset + params.limit if len(batch) > params.limit else None,
    }


def reader(kind: str):
    def read(ctx: Context, params: Read) -> dict:
        info = ctx.catalog.files.get(params.file_id)
        if not info or info.kind != kind:
            raise ToolError("file_not_authorized_or_wrong_type")
        parts = ctx.catalog.parts(params.file_id, kind)
        return _page(ctx, ((params.file_id, part) for part in parts), params)

    return read


def search_materials(ctx: Context, params: Search) -> dict:
    errors = []

    def hits():
        for item in ctx.state.available_files:
            if params.scope not in {"both", item.scope}:
                continue
            try:
                for part in ctx.catalog.parts(item.file_id, item.kind):
                    if params.keyword.casefold() in part[1].casefold():
                        yield item.file_id, part
            except Exception:
                errors.append(item.file_id)

    return {**_page(ctx, hits(), params), "unreadable_file_ids": errors}


def calculate_fft_spacing(_: Context, params: FFT) -> dict:
    return {**params.model_dump(), "spacing_hz": params.sample_rate_hz / params.fft_points}


def ask_user(ctx: Context, params: Question) -> dict:
    ctx.state.pending_question = params.question
    ctx.state.task_status = Status.WAITING
    return {"question": params.question, "status": Status.WAITING.value}


def submit_review(ctx: Context, params: Review) -> dict:
    """引用集合来自实际返回的片段，文件清单本身没有证据效力。"""
    valid = {ev.evidence_id: ev for ev in ctx.state.evidence}
    claims = [*params.requirements, *params.findings]
    for claim in claims:
        if not set(claim.evidence_ids) <= valid.keys():
            raise ToolError("invalid_evidence_id")
    task_ids = {f.file_id for f in ctx.state.available_files if f.scope == "task"}
    for finding in params.findings:
        if finding.category == "observation" and not any(
            valid[key].source_type != "code" and valid[key].file_id in task_ids
            for key in finding.evidence_ids
        ):
            raise ToolError("observation_requires_task_record")
    for text in [*(claim.text for claim in claims), *params.missing_materials]:
        if re.search(r"(?<![a-zA-Z0-9])[EF]\d{4,}(?![a-zA-Z0-9])", text):
            raise ToolError("use_evidence_ids_field_only")
    ctx.state.final_result = params
    ctx.state.requirements = params.requirements
    ctx.state.missing_materials = params.missing_materials
    ctx.state.task_status = Status.COMPLETED
    return {"accepted": True, "verdict": params.verdict}


def default_registry() -> Registry:
    registry = Registry()
    for tool in [
        Tool("list_files", "列出当前作业和已授权课程的文件编号、类型和来源。", Empty, list_files),
        Tool(
            "read_text",
            "按编号读文本并返回带行号证据，next_offset 非空可继续读。",
            Read,
            reader("text"),
        ),
        Tool(
            "read_document",
            "提取 PDF 页、DOCX 段落和表格、PPTX 幻灯片的文字证据。",
            Read,
            reader("document"),
        ),
        Tool("read_source_code", "只读源代码、行号和证据，不执行程序。", Read, reader("code")),
        Tool(
            "search_materials",
            "按关键词在当前作业或课程检索，返回匹配证据和解析失败编号。",
            Search,
            search_materials,
        ),
        Tool(
            "calculate_fft_spacing",
            "计算频率间隔，使用采样率和实际 FFT 点数。",
            FFT,
            calculate_fft_spacing,
        ),
        Tool(
            "ask_user",
            "单独调用。信息不足且无法继续时提出具体问题并等待用户。",
            Question,
            ask_user,
            True,
        ),
        Tool(
            "submit_review",
            "单独调用。提交结论和教师要求，每项用 evidence_ids 关联已读片段。",
            Review,
            submit_review,
            True,
        ),
    ]:
        registry.register(tool)
    return registry
