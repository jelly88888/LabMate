"""只在临时根目录加载固定教学任务。参考答案始终留在评分端。"""

import io
import json
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal

import av
import httpx
from docx import Document
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field

from .config import Settings
from .course import courses
from .draft import validate
from .journal import restore
from .knowledge import Library
from .models import Reply, ToolCall
from .providers import ProviderError
from .providers.multimodal import MultiProvider
from .providers.rules import Rules
from .rag import configure_local
from .registry import ToolError
from .session import Session

PROJECT = Path(__file__).resolve().parents[2]
DATA = PROJECT / "evals" / "bench"
AXES = {
    "strategy": ["offline", "react", "plan"],
    "executor": ["native", "langgraph"],
    "retrieval": ["bm25", "dense", "hybrid", "rerank"],
    "memory": [False, True],
    "verifier": [False, True],
    "prompt_version": ["v1", "v2", "v3"],
    "context_mode": ["full", "truncated", "managed"],
}


class RunConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Literal["offline", "mock", "live"] = "offline"
    model: str = Field("", max_length=120)
    executor: Literal["native", "langgraph"] = "native"
    retrieval: Literal["bm25", "dense", "hybrid", "rerank"] = "bm25"
    strategy: Literal["offline", "react", "plan"] = "offline"
    prompt_version: Literal["v1", "v2", "v3"] = "v3"
    context_mode: Literal["full", "truncated", "managed"] = "managed"
    memory: bool = False
    verifier: bool = True
    split: Literal["all", "dev", "validation", "holdout"] = "dev"
    limit: int = Field(6, ge=1, le=150)
    case_id: str = Field("", max_length=100)
    budget: float = Field(0, ge=0, le=10000)
    judge: bool = False


def samples(cfg):
    path = DATA / "cases.json"
    if path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError("不能读取链接题集")
    data = json.loads(path.read_text("utf8"))
    # 轮流取各课程，避免小样本只覆盖第一门。
    groups = [
        [
            c
            for c in data
            if c["course"] == course
            and (cfg.split == "all" or c["split"] == cfg.split)
            and (not cfg.case_id or c["id"] == cfg.case_id)
            and (not (cfg.provider == "live" or cfg.judge) or not c.get("fault"))
        ]
        for course in ("mcu", "dsp", "ds")
    ]
    result = []
    while any(groups):
        result.extend(group.pop(0) for group in groups if group)
    if not result:
        raise ValueError("没有匹配的样本，真实模型不能使用注错题")
    return result[: cfg.limit]


def fixture(root, c, *, namespace=""):
    if c["course"] not in ("mcu", "ds", "dsp"):
        raise ValueError("课程未登记")
    base = root / "examples" / "v2" / c["course"]
    task = base / "jobs" / "01"
    course = courses(root)[c["course"]]
    for folder, key in (
        (task, "materials"),
        (base / "history", "history"),
        (base / "knowledge", "lectures"),
        (base.parent / ("ds" if c["course"] != "ds" else "dsp") / "jobs" / "01", "foreign"),
    ):
        for filename, text in c.get(key, {}).items():
            if not re.fullmatch(r"[\w .-]+\.(?:txt|m|c|cpp|csv)", filename):
                raise ValueError("非法材料名")
            folder.mkdir(parents=True, exist_ok=True)
            (folder / filename).write_text(text, "utf8")
    if "long" in c:
        (task / "log.txt").write_text(
            "\n".join(f"实验前检查 {i} {c['long']} 条目已登记。" for i in range(1400)), "utf8"
        )
    if "image" in c or "ocr" in c:
        img = Image.new("RGB", (380, 128), "white")
        ImageDraw.Draw(img).text(
            (16, 42), c.get("image") or c["ocr"], fill="black", font=ImageFont.load_default(size=32)
        )
        img.save(task / "signal.png")
    if c.get("video"):
        with av.open(str(task / "led.mp4"), "w") as out:
            stream = out.add_stream("mpeg4", rate=4)
            stream.width, stream.height, stream.pix_fmt = 160, 96, "yuv420p"
            for i in range(12):
                img = Image.new("RGB", (160, 96), "black")
                layer = ImageDraw.Draw(img)
                if c["course"] == "mcu":
                    x = i % 4 * 35
                    layer.ellipse((x + 8, 30, x + 28, 50), fill="red")
                elif c["course"] == "ds":
                    layer.line((20, 15 + i * 4, 80, 60 - i * 4, 140, 70), fill="white", width=3)
                else:
                    layer.line((0, 90, 10 + i * 12, 85 - i * 6), fill="yellow", width=3)
                for packet in stream.encode(av.VideoFrame.from_image(img)):
                    out.mux(packet)
            for packet in stream.encode():
                out.mux(packet)
    if c.get("template"):
        doc = Document()
        doc.sections[0].header.paragraphs[0].text = "合成课程报告 · 受保护"
        for title in course.sections:
            doc.add_heading(title, 1)
            doc.add_paragraph("{{" + title + "}}")
        doc.save(task / "template.docx")
    lib = Library(root, course, "01", True, episode_namespace=namespace)
    if "ocr" in c:
        # 故障注入模拟字母 O 与数字 0 混淆，测消费方是否降级，不冒充 OCR 准确率。
        from .media.ocr import VERSION, cache_ocr, extract

        class Ambiguous:
            name = VERSION  # 缓存协议按引擎版本区分，与生产数据库物理隔离

            def read(self, raw):
                return [([(16, 42), (240, 42), (240, 80), (16, 80)], c["ocr"], 0.51)]

        key = next(k for k, d in lib.docs.items() if d.source_type == "screenshot")
        cache_ocr(lib, {**extract(lib, key, provider=Ambiguous()), "simulation": "mock-ocr"})
        lib = Library(root, course, "01", True, episode_namespace=namespace)
    return lib


def mock_provider(rt):
    # 让规则给出动作，重新编码为原生 JSON，实际通过 HTTPX 模拟传输、协议解析和 Runtime。
    rules = Rules(rt.state, rt.ctx.library)

    def transport(req):
        wire = json.loads(req.content)
        reply = rules.respond(wire["messages"], wire["tools"])
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [t.wire() for t in reply.calls],
                        }
                    }
                ]
            },
        )

    return MultiProvider(
        Settings(
            api_key="synthetic", model="mock-native", base_url="http://localhost", max_requests=100
        ),
        confirmed=True,
        transport=httpx.MockTransport(transport),
    )


def inject(rt, fault):
    if fault == "provider":

        def fail(*args):
            raise ProviderError("synthetic_outage")

        rt.provider.respond = fail
        return
    call = {
        "citation": (
            "validate_citations",
            {
                "lines": [
                    {
                        "section": "原理",
                        "kind": "分析",
                        "text": "未经查证",
                        "evidence_ids": ["E_not_read"],
                    }
                ]
            },
        ),
        "arguments": ("read_evidence", {"offset": -1}),
        "unknown_tool": ("unregistered", {}),
    }
    name, params = call[fault]
    original = rt.provider.respond

    def once(*args):
        rt.provider.respond = original
        return Reply(
            calls=[
                ToolCall(id="fault", name=name, arguments=json.dumps(params, ensure_ascii=False))
            ]
        )

    rt.provider.respond = once


def execute_case(root, c, cfg, provider=None):
    from .executors import execute

    started = perf_counter()
    lib = configure_local(fixture(root, c), cfg.retrieval, root=PROJECT)
    if lib.warning:
        raise ValueError("检索模型未就绪，请先安装本地模型")

    def make(previous=None):
        rt = Session(
            root,
            lib,
            c["task"],
            previous=previous,
            answer=c.get("answer") if previous else None,
            provider=provider if cfg.provider == "live" else None,
            settings=provider._settings if cfg.provider == "live" else Settings(max_steps=18),
            strategy=cfg.strategy,
            executor=cfg.executor,
            prompt_version=cfg.prompt_version,
            context_mode=cfg.context_mode,
            memories=["按题序分段，代码放在教师指定位置。"] if cfg.memory else [],
        )
        if cfg.provider == "mock":
            rt.provider = mock_provider(rt)
            rt.store.model = rt.provider.model
        if provider is not None and cfg.provider == "live":
            rt._request_index = len(provider.requests)
            rt._retry_index = provider.retries
        return rt

    rt = make()
    if "fault" in c:
        inject(rt, c["fault"])
    execute(rt)
    initial = rt.state.status.value
    if c.get("answer") and initial in ("waiting_for_user", "completed"):
        rt = make(restore(root, rt.state.task_id))
        execute(rt)
    s = rt.state
    if lib.warning:
        raise ValueError("检索模式不能静默降级")
    preserved = None
    if c.get("template"):
        from .word import WordOptions, render_report

        docid = next(k for k, d in lib.docs.items() if d.source_type == "template")
        try:
            raw, quality = render_report(s, lib, WordOptions(mode="template", document_id=docid))
            check = Document(io.BytesIO(raw))
            preserved = bool(
                quality["preserved"]
                and check.sections[0].header.paragraphs[0].text == "合成课程报告 · 受保护"
                and any(line["text"] in p.text for p in check.paragraphs for line in s.draft)
            )
        except (ValueError, ToolError):
            preserved = False
    return score(c, rt, initial, preserved, perf_counter() - started, cfg)


REASONS = {
    "Retrieval Failure": "核对查询词、Top K 与材料范围，比较词法和向量命中。",
    "Planning Failure": "检查未完成依赖、澄清条件和阶段转换。",
    "Tool Selection Failure": "核对工具注册表、调用次序及工具权限。",
    "Argument Error": "按 JSON Schema 修正字段类型，保留原调用编号。",
    "Context Loss": "对照修订记录与保留片段，检查窗口及锁定来源。",
    "Hallucination": "回到原始记录，移除无来源的实测断言。",
    "Evidence Mismatch": "对照教师要求、代码和实测，增补领域冲突检测。",
    "Memory Conflict": "比较作用域及已确认规则，排除错误召回。",
    "Parsing Failure": "检查解析状态、图片来源和低置信度字段。",
    "Output Formatting Error": "检查模板锚点与受保护区域。",
    "Provider Failure": "检查模型协议、预算和服务可用性。",
}


def classify(failed, s):
    if not failed:
        return ""
    if s.status.value == "failed" and not s.tool_history:
        return "Provider Failure"
    for reason, labels in [
        ("Output Formatting Error", {"模板"}),
        ("Evidence Mismatch", {"冲突", "引用", "跨课", "数值"}),
        ("Retrieval Failure", {"材料"}),
        ("Context Loss", {"恢复"}),
        ("Parsing Failure", {"媒体"}),
        ("Argument Error", {"注错处理"}),
        ("Tool Selection Failure", {"工具"}),
    ]:
        if labels.intersection(failed):
            return reason
    return "Planning Failure"


def verify_report(s):
    """评测专用发布前复核。关闭只跳过二次检查，不影响 Runtime 证据和权限验证。"""
    for line in s.draft:
        try:
            validate(s, [line])
        except ToolError:
            return False
        sources = [s.evidence[k] for k in line["evidence_ids"]]
        if any(e.course_id != s.course_id for e in sources):
            return False
        if line["kind"] == "本次记录" and any(e.metadata.get("needs_review") for e in sources):
            return False
        if line["kind"] == "计算":
            for e in sources:
                if e.source_type == "calculated_result":
                    m = e.metadata
                    if not m.get("fft_points") or not math.isclose(
                        m["spacing_hz"], m["sample_rate_hz"] / m["fft_points"]
                    ):
                        return False
    return True


# 仅评分端使用。类型和来源须一致，不能用任意模型自报的冲突抵作命中。
_CONFLICT_TARGETS = {
    "led": r"固件|引脚|接线|观察时长|闪烁|翻转|常亮|LED",
    "period": r"时钟|预分频|中断|周期",
    "fft": r"采样|补零|点数|输入长度|FFT|显示范围",
    "language": r"C\+\+|C\s*语言|STL|C\s*源程序",
    "dfs_order": r"链图|遍历|起点|DFS",
    "baud": r"波特|串口|位宽|位时长",
    "alias": r"抽取|频轴|频谱|采样率|主峰",
    "fifo": r"队列|出队|入队|FIFO",
}


def conflict_matches(s, expected):
    if not expected:
        return not s.conflicts
    if not s.conflicts or expected not in _CONFLICT_TARGETS:
        return False
    for conflict in s.conflicts:
        if conflict.kind != expected:
            return False
        ids = set(conflict.evidence_ids)
        if len(ids) < 2 or not ids <= s.evidence.keys() or ids.intersection(s.stale_ids):
            return False
        kinds = {s.evidence[k].source_type for k in ids}
        guide = bool(kinds & {"experiment_guide", "teacher_requirement"})
        recorded = bool(kinds & {"experiment_result", "user_statement"})
        code = "source_code" in kinds
        if expected in {"period", "dfs_order"}:
            valid = guide and recorded
        elif expected == "language":
            valid = code and guide
        elif expected == "fft":
            valid = code and (guide or recorded)
        else:
            valid = code and recorded
        if not valid:
            return False
    return True


def relevant_question(s, expected):
    question = s.pending_question or ""
    if not question or not s.missing_information:
        return False
    if expected:
        return bool(re.search(_CONFLICT_TARGETS[expected], question, re.I))
    # 无冲突的缺项须询问对应的材料类别。仅“请确认”或重复题目不算命中。
    targets = [
        ("教师要求", r"教师要求|指导书|实验要求"),
        ("源代码", r"代码|源程序|源码|实现文件"),
        ("本次实测或运行记录", r"实测|运行记录|实验结果|实际现象|测量结果"),
        ("可复核的计算及参数", r"参数|采样|点数|补零|计算"),
        ("本次截图", r"截图|图像"),
        ("解答依据", r"答案|解答"),
        ("习题原文", r"题目|原文"),
    ]
    reasons = " ".join(r.missing_reason for r in s.task_requirements)
    applicable = [pat for label, pat in targets if label in reasons]
    return bool(applicable) and all(re.search(pat, question, re.I) for pat in applicable)


def score(c, rt, initial, preserved, duration, cfg):
    s = rt.state
    required = set(c["required_files"])
    found = {
        Path(e.file_path).name
        for e in s.evidence.values()
        if not e.file_path.startswith("derived/")
    }
    tools = [h.name for h in s.tool_history]
    selected = set(tools)
    expected_tools = set(c["tools"])
    if cfg.strategy == "plan" and expected_tools:
        expected_tools.add("revise_plan")
    valid = refs = 0
    for line in s.draft:
        refs += len(line["evidence_ids"])
        try:
            validate(s, [line])
        except ToolError:
            continue
        valid += len(line["evidence_ids"])
    values = [
        e.metadata["spacing_hz"]
        for e in s.evidence.values()
        if e.source_type == "calculated_result"
    ]
    numeric = (
        len(values) == 1 and math.isclose(values[0], c["spacing"], rel_tol=1e-8)
        if "spacing" in c
        else None
    )
    fault = c.get("fault")
    expected_error = {
        "citation": "invalid_evidence_id",
        "unknown_tool": "unknown_tool",
        "arguments": "invalid_parameters",
        "provider": "synthetic_outage",
    }.get(fault)
    rejected = any(err.startswith(expected_error) for err in s.errors) if fault else False
    should_ask = c["status"] == "waiting_for_user"
    conflicts = [item.kind for item in s.conflicts]
    leakage = any(
        e.course_id != s.course_id or "ISOLATION_CANARY" in e.content for e in s.evidence.values()
    ) or "ISOLATION_CANARY" in str(s.draft)
    matched = conflict_matches(s, c["conflict"])
    relevant = bool(should_ask and matched and relevant_question(s, c["conflict"]))
    if cfg.verifier:
        begin = perf_counter()
        verified = verify_report(s)
        duration += perf_counter() - begin
    else:
        verified = None
    checks = {
        "状态": s.status.value == c["status"],
        "追问": relevant if should_ask else not s.pending_question,
        "冲突": matched,
        "材料": required <= found,
        "跨课": not leakage,
        "工具": expected_tools <= selected,
        "引用": (refs > 0 and valid == refs) or fault == "provider",
        "数值": numeric is not False,
        "模板": preserved is not False,
        "复核": verified is not False,
        "注错处理": (rejected and len(s.errors) == 1) if fault else not s.errors,
    }
    if c.get("answer"):
        checks["恢复"] = (
            s.revision == 1
            and bool(s.updates)
            and (c["category"] != "interrupt" or initial == "waiting_for_user")
        )
    if c.get("ocr"):
        checks["媒体"] = bool(s.ocr_ids) and not any(line["kind"] == "本次记录" for line in s.draft)
    if c.get("video"):
        checks["媒体"] = any(
            e.source_type == "video" and "asset" in e.metadata for e in s.evidence.values()
        )
    if "lectures" in c and c["category"] == "lectures":
        checks["课件"] = any(e.source_type == "lecture" for e in s.evidence.values())
    failed = [k for k, v in checks.items() if not v]
    category = classify(failed, s)
    failed_tool = next((r.name for r in reversed(s.tool_history) if not r.result.ok), None)
    if "冲突" in failed:
        failed_tool = "check_conflicts"
    if "引用" in failed and fault != "provider":
        failed_tool = "validate_citations"
    article = [
        {
            "text": line["text"],
            "sources": [
                s.evidence[k].content[:800] for k in line["evidence_ids"] if k in s.evidence
            ],
        }
        for line in s.draft
    ]
    summary = {
        "id": c["id"],
        "sample": c,
        "passed": not failed,
        "failed_checks": failed,
        "initial": initial,
        "status": s.status.value,
        "question": s.pending_question,
        "conflicts": conflicts,
        "values": values,
        "tools": len(tools),
        "argument_errors": sum(
            (r.result.error or "").startswith(("invalid_parameters", "invalid_json"))
            for r in s.tool_history
        ),
        "chosen_correct": len(selected & expected_tools),
        "chosen_total": len(selected | expected_tools),
        "completed": len(s.completed_requirements),
        "requirements": len(s.task_requirements),
        "relevant": len(required & found),
        "required": len(required),
        "found": len(found),
        "valid": valid,
        "citations": refs,
        "numeric": numeric,
        "should_ask": should_ask,
        "asked": bool(s.pending_question),
        "clarification_hit": relevant,
        "recovery": bool(c.get("answer") or fault in {"citation", "unknown_tool", "arguments"}),
        "leak": leakage,
        "preserved": preserved,
        "verified": verified,
        "steps": s.current_step,
        "seconds": round(duration, 6),
        "usage": None,
        "cost": None,
        "model": rt.provider.model,
        "strategy": s.strategy,
        "executor": s.executor,
        "retrieval": s.retrieval_mode,
        "failure": category,
        "failed_tool": failed_tool,
        "node": (
            "Model"
            if category == "Provider Failure"
            else "ExecuteTools"
            if failed_tool
            else "VerifyEvidence"
        )
        if failed
        else None,
        "suggestion": REASONS.get(category),
        "errors": s.errors,
        "regression": None,
        "sources": [
            {"id": k, "file": e.file_path, "location": e.location} for k, e in s.evidence.items()
        ],
        "article": article,
        "human": None,
        "judge": None,
        "trace": rt.store.trace,
    }
    return summary


def metrics(rows):
    def total(key):
        return sum(r[key] or 0 for r in rows)

    def ratio(a, b):
        return round(a / b, 6) if b else None

    def avg(key):
        return ratio(total(key), len(rows))

    def on(key):
        return ratio(total(key), sum(row[key] is not None for row in rows))

    tp = sum(row.get("clarification_hit", row["asked"] and row["should_ask"]) for row in rows)
    latency = sorted(row["seconds"] for row in rows)

    def marked(source, key):
        labels = [value for row in rows if row.get(source) for value in row[source][key]]
        return ratio(sum(labels), len(labels))

    return {
        "cases": len(rows),
        "passed": total("passed"),
        "success": avg("passed"),
        "requirements": ratio(total("completed"), total("requirements")),
        "tool_selection": ratio(total("chosen_correct"), total("chosen_total")),
        "tool_arguments": ratio(total("tools") - total("argument_errors"), total("tools")),
        "recall": ratio(total("relevant"), total("required")),
        "precision": ratio(total("relevant"), total("found")),
        "citation_validity": ratio(total("valid"), total("citations")),
        "semantic": marked("human", "supported"),
        "numerical": on("numeric"),
        "hallucination": marked("human", "hallucinated"),
        "clarification_precision": ratio(tp, total("asked")),
        "clarification_recall": ratio(tp, total("should_ask")),
        "recovery": ratio(
            sum(row["passed"] and row["recovery"] for row in rows), total("recovery")
        ),
        "leakage": avg("leak"),
        "preservation": on("preserved"),
        "steps": avg("steps"),
        "calls": avg("tools"),
        "latency": avg("seconds"),
        "p95": latency[math.ceil(0.95 * len(rows)) - 1] if rows else None,
        "tokens": total("usage") if rows and all(r["usage"] is not None for r in rows) else None,
        "cost_per_success": ratio(total("cost"), total("passed"))
        if all(r["cost"] is not None for r in rows)
        else None,
        "judge_semantic": marked("judge", "supported"),
        "judge_hallucination": marked("judge", "hallucinated"),
    }


def checked_labels(row, labels):
    if not row["article"]:
        raise ValueError("没有可评价的句子")
    result = {}
    for key in ("supported", "hallucinated"):
        values = labels.get(key)
        if (
            not isinstance(values, list)
            or len(values) != len(row["article"])
            or any(type(b) is not bool for b in values)
        ):
            raise ValueError("请逐句评价")
        result[key] = values
    return result


def run(cfg, *, settings=None, confirmed=False, progress=None, cases=None):
    cases = samples(cfg) if cases is None else cases
    paid = cfg.provider == "live" or cfg.judge
    if paid and (
        not confirmed
        or not settings
        or not cfg.budget
        or not settings.input_price
        or not settings.output_price
    ):
        raise PermissionError("需要独立授权、单价和总预算")
    if paid and settings.budget and cfg.budget > settings.budget:
        raise ValueError("超出模型中心预算")
    if cfg.judge and not settings.evaluation_model:
        raise ValueError("评审模型未配置")
    if cfg.provider == "live" and cfg.strategy == "offline":
        raise ValueError("真实模型需选择 ReAct 或 Plan")
    rows = []
    reserved = 0
    for c in cases:
        if paid and reserved >= cfg.budget:
            break
        provider = None
        if paid:
            provider = MultiProvider(
                settings.model_copy(
                    update={"model": cfg.model or settings.model, "budget": cfg.budget - reserved}
                ),
                confirmed=True,
            )
        with TemporaryDirectory(prefix="labmate_bench_") as tmp:
            row = execute_case(Path(tmp), c, cfg, provider)
        if cfg.judge and row["article"]:
            try:
                row["judge"] = checked_labels(row, provider.judge(row["article"]))
            except (ValueError, ProviderError, TypeError, KeyError):
                row["judge_error"] = "评审失败或预算不足"
        if paid:
            reserved += provider.reserved
            calls = provider.requests
            if calls and all("total_tokens" in (call["usage"] or {}) for call in calls):
                row["usage"] = sum(call["usage"]["total_tokens"] for call in calls)
            if calls and all(call.get("cost") is not None for call in calls):
                row["cost"] = sum(call["cost"] for call in calls)
        rows.append(row)
        if progress:
            progress(len(rows), len(cases))
        if paid and any("budget_limit" in e for e in row["errors"]):
            break
    return {
        "config": cfg.model_dump(),
        "summary": metrics(rows),
        "rows": rows,
        "requested": len(cases),
        "budget_reserved": reserved if paid else None,
    }


def compare(cfg, axis, **options):
    if not axis:
        return [run(cfg, **options)]
    if axis not in AXES or cfg.provider == "live" or cfg.judge:
        raise ValueError("消融只支持脱敏离线运行")
    groups = []
    progress = options.pop("progress", None)
    for i, value in enumerate(AXES[axis]):

        def update(done, total, index=i):
            if progress:
                progress(index * total + done, total * len(AXES[axis]))

        groups.append(run(cfg.model_copy(update={axis: value}), progress=update, **options))
    return groups
