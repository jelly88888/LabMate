import json

import pytest
from conftest import EXAMPLES, make, submit, turn

from labmate.materials import Catalog
from labmate.models import AgentState, Reply, Status
from labmate.providers.mock import MockProvider
from labmate.runtime import Runtime
from labmate.storage import read_trace

READ = make("read_text", "read", file_id="F0001")


def runner(task, script, **kwargs):
    return Runtime(
        Catalog(task, "CS"), "检查", MockProvider(script), runs=task.parent / "runs", **kwargs
    )


def test_normal_run_and_saved_state(task):
    rt = runner(task, [turn(READ), turn(submit())])
    assert rt.state.task_status == Status.PENDING
    assert rt.step().task_status == Status.RUNNING
    state = rt.run()
    assert state.task_status == Status.COMPLETED
    assert state.current_step == 2
    saved = AgentState.model_validate_json((rt.store.path / "state.json").read_bytes())
    assert saved == state
    assert "要求.md" in (rt.store.path / "report.md").read_text(encoding="utf-8")
    assert rt.step().current_step == 2


def test_multi_call_and_matching_ids(task):
    state = runner(
        task, [turn(make("unknown", "a"), READ, make("list_files", "b")), turn(submit())]
    ).run()
    tools = [m for m in state.messages if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tools] == ["a", "read", "b", "submit"]
    assert [json.loads(m["content"])["ok"] for m in tools] == [False, True, True, True]
    assert state.task_status == Status.COMPLETED


def test_terminal_cannot_use_evidence_in_same_turn(task):
    state = runner(task, [turn(READ, submit()), turn(submit())]).run()
    assert state.errors == ["terminal_requires_separate_turn"]
    assert state.task_status == Status.COMPLETED


def test_recover_from_invalid_citation(task):
    state = runner(task, [turn(submit()), turn(READ), turn(submit())]).run()
    assert state.errors == ["invalid_evidence_id"]
    assert state.final_result and len(state.evidence) == 1


def test_ask_answer(task):
    rt = runner(
        task, [turn(make("ask_user", question="请确认是否缺少输出？")), turn(READ), turn(submit())]
    )
    assert rt.run().task_status == Status.WAITING
    assert rt.state.pending_question
    assert rt.step().current_step == 1
    rt.answer("缺少输出")
    assert rt.state.messages[-1] == {"role": "user", "content": "缺少输出"}
    assert rt.run().task_status == Status.COMPLETED


def test_max_steps(task):
    state = runner(task, [turn(READ), turn(submit())], max_steps=1).run()
    assert state.task_status == Status.LIMIT and state.final_result is None
    assert state.current_step == 1 and state.errors == ["max_steps"]


def test_repetition_cancels_remaining_batch(task):
    call = make("list_files")
    state = runner(task, [turn(call), turn(call), turn(call, READ)]).run()
    assert state.task_status == Status.FAILED
    assert state.errors == ["repeated_action", "batch_cancelled"]
    assert not state.evidence and len(state.tool_history) == 4


@pytest.mark.parametrize("fault", [Reply(content="声称已完成"), RuntimeError("内部错误")])
def test_invalid_reply_or_provider_exception(task, fault):
    rt = runner(task, [fault])
    state = rt.run()
    assert state.task_status == Status.FAILED
    assert not (rt.store.path / "report.md").exists()
    assert "内部错误" not in str(state.errors)


def test_tool_failure_does_not_end_other_calls(task):
    (task / "a.docx").write_bytes(b"invalid")
    state = runner(
        task,
        [
            turn(
                make("read_document", "bad", file_id="F0001"),
                make("read_text", "good", file_id="F0002"),
            ),
            turn(submit()),
        ],
    ).run()
    assert state.errors[0].startswith("tool_failed:")
    assert state.task_status == Status.COMPLETED
    assert state.evidence[0].file_name == "要求.md"


def test_trace_and_redaction(task):
    secret = "offline-placeholder-credential"
    (task / "要求.md").write_text(secret + " <think>隐藏</think> 数据", encoding="utf-8")
    rt = runner(task, [turn(READ), turn(submit())], secret=secret)
    state = rt.run()
    trace = read_trace(task.parent / "runs", state.task_id)
    assert all(row["token_usage"] is None and row["execution_time"] >= 0 for row in trace)
    assert [row["tool_name"] for row in trace if row["event"] == "tool"] == [
        "read_text",
        "submit_review",
    ]
    assert trace[-1]["status"] == "completed"
    for path in rt.store.path.iterdir():
        text = path.read_text(encoding="utf-8")
        assert secret not in text and "隐藏" not in text
    with pytest.raises(ValueError):
        read_trace(task.parent / "runs", "../../outside")


@pytest.mark.parametrize(
    ("folder", "verdict"),
    [
        ("signal", "consistent"),
        ("led", "insufficient"),
        ("dfs_ok", "consistent"),
        ("dfs_wrong", "inconsistent"),
    ],
)
def test_examples(tmp_path, folder, verdict):
    path = EXAMPLES / folder
    original = {f.name: f.read_bytes() for f in path.iterdir()}
    rt = Runtime(Catalog(path, "example"), "检查", MockProvider(), runs=tmp_path / "runs")
    state = rt.run()
    assert state.final_result.verdict == verdict
    assert state.requirements and not state.errors
    assert {f.name: f.read_bytes() for f in path.iterdir()} == original
    if folder == "signal":
        fft = next(r for r in state.tool_history if r.name == "calculate_fft_spacing")
        assert fft.result.data["spacing_hz"] == pytest.approx(500 / 20822)
    if folder == "led":
        assert state.missing_materials and not any(
            c.category == "observation" for c in state.final_result.findings
        )


def test_empty_task_waits(tmp_path):
    folder = tmp_path / "empty"
    folder.mkdir()
    rt = Runtime(Catalog(folder, "A"), "检查", MockProvider(), runs=tmp_path / "runs")
    assert rt.run().task_status == Status.WAITING
    assert not rt.state.final_result and not rt.state.evidence


def test_no_writes_to_materials(task):
    with pytest.raises(ValueError):
        Runtime(Catalog(task, "A"), "检查", MockProvider(), runs=task / "runs")
    assert not (task / "runs").exists()
