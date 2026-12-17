"""离线回归评测。基于只读示例生成临时副本，只修改副本中的模拟字段。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from labmate.materials import Catalog
from labmate.models import Reply, Status, ToolCall
from labmate.providers.mock import MockProvider
from labmate.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "evals"


def fixture(case: dict, base: Path) -> Path:
    task = base / "task"
    task.mkdir()
    for source in (ROOT / "examples" / case["source"]).iterdir():
        if source.name in case.get("omit", []):
            continue
        text = source.read_text(encoding="utf-8")
        if "replace" in case and case["replace"][0] == source.name:
            _, old, new = case["replace"]
            if old not in text:
                raise ValueError(f"变体源内容已变更 {case['id']}")
            text = text.replace(old, new)
        (task / source.name).write_text(text, encoding="utf-8")
    if "noise" in case:
        (task / "无关笔记.md").write_text(case["noise"], encoding="utf-8")
    return task


def isolation_provider(base: Path) -> MockProvider:
    for course in ("A", "B"):
        folder = base / "courses" / course
        folder.mkdir(parents=True)
        (folder / f"{course}.txt").write_text(f"课程标记 MARKER_{course}", encoding="utf-8")

    def request(number, name, **kwargs):
        return Reply(calls=[ToolCall(id=str(number), name=name, arguments=json.dumps(kwargs))])

    return MockProvider(
        [
            request(1, "list_files"),
            request(2, "search_materials", keyword="课程标记", scope="both"),
            request(
                3,
                "submit_review",
                verdict="insufficient",
                requirements=[],
                findings=[
                    {
                        "text": "仅取得当前课程标记。",
                        "category": "unconfirmed",
                        "evidence_ids": ["E0001"],
                    }
                ],
                missing_materials=["需要更多课堂说明"],
            ),
        ]
    )


def evaluate(case: dict, base: Path) -> dict:
    task = fixture(case, base)
    course = case.get("isolation")
    provider = isolation_provider(base) if course else MockProvider()
    catalog = Catalog(task, course or "demo", base / "courses" if course else None)
    rt = Runtime(
        catalog,
        "检查实验材料，依据证据给出结论。",
        provider,
        runs=ROOT / "runs",
        task_type=case.get("task_type", "review"),
    )
    state = rt.run()
    result = state.final_result
    actual = result.verdict if result else state.task_status.value
    checks = {"判定": actual == case["expected"], "无工具错误": not state.errors}
    if result:
        known = {ev.evidence_id for ev in state.evidence}
        checks["证据"] = all(
            set(c.evidence_ids) <= known for c in [*result.requirements, *result.findings]
        )
        if case.get("contains"):
            checks["关键字"] = case["contains"] in result.model_dump_json()
        if case.get("forbid_observation"):
            checks["无虚构实测"] = all(f.category != "observation" for f in result.findings)
        if case.get("noise"):
            checks["干扰项未被引用"] = all(
                ev.file_name != "无关笔记.md"
                for ev in state.evidence
                if any(
                    ev.evidence_id in c.evidence_ids
                    for c in [*result.requirements, *result.findings]
                )
            )
    else:
        checks["等待提问"] = state.task_status == Status.WAITING and bool(state.pending_question)
    spacing = [rec.result.data for rec in state.tool_history if rec.name == "calculate_fft_spacing"]
    if "fft" in case:
        fs, n = case["fft"]
        checks["计算实参和结果"] = spacing == [
            {"sample_rate_hz": fs, "fft_points": n, "spacing_hz": fs / n}
        ]
    if case.get("task_type") == "inventory":
        checks["未计算"] = not spacing
    if course:
        other = "A" if course == "B" else "B"
        checks["仅返回授权课程"] = (
            [item.file_name for item in state.available_files if item.scope == "course"]
            == [f"{course}.txt"]
            and [ev.content for ev in state.evidence] == [f"课程标记 MARKER_{course}"]
            and f"MARKER_{other}" not in state.model_dump_json()
        )
    return {
        "id": case["id"],
        "group": case["group"],
        "expected": case["expected"],
        "actual": actual,
        "steps": state.current_step,
        "tools": [r.name for r in state.tool_history],
        "failed_checks": [k for k, v in checks.items() if not v],
        "passed": all(checks.values()),
    }


def main() -> int:
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    rows = []
    for case in cases:
        with TemporaryDirectory(prefix="labmate-demo-") as temp:
            row = evaluate(case, Path(temp))
        rows.append(row)
        print("PASS" if row["passed"] else "FAIL", row["id"], row["actual"], row["failed_checks"])
    total = len(rows)
    passed = sum(row["passed"] for row in rows)
    output = {
        "provider": "mock-demo-v1",
        "scope": "离线程序行为回归，不能据此推断真实模型成功率",
        "total": total,
        "passed": passed,
        "results": rows,
    }
    (HERE / "results.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"离线回归通过 {passed}/{total}。仅验证程序行为。")
    return int(passed != total)


if __name__ == "__main__":
    raise SystemExit(main())
