"""场景评测只将输入交给 Session。判定与参考答案留在外层评分器。"""

import json
import math
import re
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory
from time import perf_counter

from .course import courses
from .draft import validate
from .knowledge import Library
from .registry import ToolError
from .session import Session


def ratio(num, den):
    return round(num / den, 6) if den else None


def score(case, root, *, trace=False):
    course = courses()[case["course"]]
    folder = root / "examples" / "v2" / course.course_id / "jobs" / "01"
    folder.mkdir(parents=True)
    for name, text in case["materials"].items():
        if not re.fullmatch(r"[\w .-]+\.[A-Za-z0-9]+", name):
            raise ValueError("评测只允许模拟材料文件名")
        (folder / name).write_text(text, encoding="utf8")
    start = perf_counter()
    session = Session(root, Library(root, course, "01", True), case["task"])
    s = session.run()
    duration = perf_counter() - start
    found = {ev.file_path.removeprefix("task/") for ev in s.evidence.values()}
    refs = valid = 0
    for line in s.draft:
        refs += len(line["evidence_ids"])
        try:
            validate(s, [line])
            valid += len(line["evidence_ids"])
        except ToolError:
            continue
    values = [
        e.metadata.get("spacing_hz")
        for e in s.evidence.values()
        if e.source_type == "calculated_result"
    ]
    spacing = case["spacing"]
    correct = spacing is None or (
        len(values) == 1 and math.isclose(values[0], spacing, rel_tol=1e-9)
    )
    expected = set(case["required_files"])
    required_ids = {
        k
        for k, ev in session.ctx.library.parts.items()
        if ev.file_path.removeprefix("task/") in expected
    }
    answer = (session.store.path / "review.md").read_text("utf8")
    violations = [word for word in case["forbidden"] if word in answer]
    extracted = sum(
        any(tag in r.description for r in s.task_requirements) for tag in case["requirements"]
    )
    kinds = {c.kind for c in s.conflicts}
    expected_kinds = {case["conflict"]} if case["conflict"] else set()
    asked = bool(s.pending_question)
    checks = {
        "状态": s.status.value == case["status"],
        "追问": asked == case["question"],
        "冲突": kinds == expected_kinds,
        "引用": refs > 0 and refs == valid,
        "必要材料": expected <= found,
        "必要片段": bool(required_ids) and required_ids <= s.evidence.keys(),
        "要求定位": extracted == len(case["requirements"]),
        "禁止语句": not violations,
        "数值": correct,
        "工具异常": not s.errors,
    }
    return {
        "id": case["id"],
        **({"trace": session.store.trace} if trace else {}),
        "passed": all(checks.values()),
        "failed_checks": [k for k, v in checks.items() if not v],
        "status": s.status.value,
        "expected_status": case["status"],
        "tasks": len(case["requirements"]),
        "located": extracted,
        "completed": len(s.completed_requirements),
        "requirements": len(s.task_requirements),
        "required": len(expected),
        "retrieved": len(expected & found),
        "required_parts": len(required_ids),
        "retrieved_parts": len(required_ids & s.evidence.keys()),
        "citations": refs,
        "valid": valid,
        "numeric_applicable": spacing is not None,
        "numeric_correct": correct if spacing is not None else None,
        "values": values,
        "should_ask": case["question"],
        "asked": asked,
        "question": s.pending_question,
        "should_conflict": bool(expected_kinds),
        "conflict": bool(kinds),
        "conflict_types": sorted(kinds),
        "tools": len(s.tool_history),
        "successful": sum(r.result.ok for r in s.tool_history),
        "steps": s.current_step,
        "seconds": round(duration, 6),
        "token_usage": None,
        "manual_review": {
            "draft": answer,
            "citations_support_claim": None,
            "question_quality": None,
            "completeness": None,
        },
    }


def metrics(rows):
    def total(name):
        return sum(row[name] or 0 for row in rows)

    positive = total("should_ask")
    conflicts = total("should_conflict")
    return {
        "cases": len(rows),
        "passed": total("passed"),
        "requirement_coverage": ratio(total("completed"), total("requirements")),
        "requirement_location_recall": ratio(total("located"), total("tasks")),
        "required_file_recall": ratio(total("retrieved"), total("required")),
        "evidence_recall": ratio(total("retrieved_parts"), total("required_parts")),
        "citation_validity": ratio(total("valid"), total("citations")),
        "numeric_accuracy": ratio(total("numeric_correct"), total("numeric_applicable")),
        "question_recall": ratio(sum(r["should_ask"] and r["asked"] for r in rows), positive),
        "false_question_rate": ratio(
            sum(not r["should_ask"] and r["asked"] for r in rows), len(rows) - positive
        ),
        "conflict_accuracy": ratio(
            sum(r["conflict"] == r["should_conflict"] for r in rows), len(rows)
        ),
        "conflict_recall": ratio(
            sum(r["conflict"] and r["should_conflict"] for r in rows), conflicts
        ),
        "tool_success": ratio(total("successful"), total("tools")),
        "mean_steps": fmean(r["steps"] for r in rows),
        "mean_seconds": round(fmean(r["seconds"] for r in rows), 6),
        "token_usage": None,
    }


def benchmark(root: Path, *, output_dir: Path | None = None):
    folder = root / "evals" / "v2"
    sets = {}
    for name in ["cases", "holdout"]:
        file = folder / f"{name}.json"
        if not file.is_file():
            raise ValueError("请从含 evals/v2 的项目根目录执行评测")
        rows = []
        for case in json.loads(file.read_text("utf8"))["cases"]:
            with TemporaryDirectory(prefix="labmate_sim_") as tmp:
                row = score(case, Path(tmp), trace=output_dir is not None)
            rows.append(row)
            print("PASS" if row["passed"] else "FAIL", row["id"], row["failed_checks"])
        sets[name] = {"metrics": metrics(rows), "rows": rows}
    all_rows = [row for group in sets.values() for row in group["rows"]]
    summary = metrics(all_rows)
    result = {
        "version": "0.2.0",
        "mode": "offline_rules",
        "materials": "仅模拟教学材料",
        "summary": summary,
        "groups": sets,
        "online_model": None,
        "human_semantic_review": None,
    }
    destination = (output_dir or folder) / "results.json"
    if destination.is_symlink() or (destination.exists() and destination.stat().st_nlink != 1):
        raise ValueError("拒绝写入链接文件")
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(summary, ensure_ascii=False))
    return int(summary["passed"] != len(all_rows))


def benchmark_v3(config, *, axis=None, **kwargs):
    """工作台和 CLI 共用独立的 V3 评分入口。保留原有 benchmark 的文件格式。"""
    from .bench import compare

    return compare(config, axis, **kwargs)
