import json

import pytest
from conftest import make, submit, turn

from labmate.materials import Catalog
from labmate.models import AgentState, Reply, Status
from labmate.providers.mock import MockProvider
from labmate.registry import Context, Tool, arguments
from labmate.runtime import Runtime
from labmate.storage import read_trace
from labmate.tools import Empty, default_registry


@pytest.mark.parametrize("raw", ['{"n":NaN}', '{"n":1e9999}', '{"n":' + "[" * 40 + "]" * 40 + "}"])
def test_nonstandard_or_deep_json(raw):
    with pytest.raises(ValueError):
        arguments(raw)


def test_no_observation_from_code_alone(task):
    (task / "a.c").write_text("LED_Toggle();")
    cat = Catalog(task, "cs")
    ctx = Context(
        AgentState(course_id="cs", user_goal="检查", available_files=list(cat.files.values())), cat
    )
    reg = default_registry()
    reg.invoke(ctx, make("read_source_code", file_id="F0001"))
    body = json.loads(submit().arguments)
    body["findings"][0]["category"] = "observation"
    error = reg.invoke(ctx, make("submit_review", **body)).error
    assert error == "observation_requires_task_record"
    assert ctx.state.final_result is None


def test_blank_is_not_evidence(task):
    (task / "要求.md").write_text("\n  \n")
    assert list(Catalog(task, "CS").parts("F0001", "text")) == []


def test_failed_turn_keeps_known_usage(task, tmp_path):
    provider = MockProvider([Reply(content="无工具调用", usage={"prompt_tokens": 23})])
    rt = Runtime(Catalog(task, "cs"), "核查", provider, runs=tmp_path / "runs")
    assert rt.run().task_status == Status.FAILED
    events = read_trace(tmp_path / "runs", rt.state.task_id)
    assert events[1]["token_usage"] == {"prompt_tokens": 23}


def test_tool_extension_without_runtime_change(task, tmp_path):
    reg = default_registry()
    reg.register(
        Tool(
            "count_files", "文件数", Empty, lambda ctx, _: {"count": len(ctx.state.available_files)}
        )
    )
    rt = Runtime(
        Catalog(task, "cs"),
        "清点",
        MockProvider([turn(make("count_files"))]),
        registry=reg,
        runs=tmp_path / "runs",
    )
    assert rt.step().tool_history[0].result.data == {"count": 1}


def test_inventory_rules_do_not_calculate(tmp_path):
    from conftest import EXAMPLES

    rt = Runtime(
        Catalog(EXAMPLES / "signal", "CS"),
        "只清点材料",
        MockProvider(),
        task_type="inventory",
        runs=tmp_path / "runs",
    )
    assert rt.run().task_status == Status.COMPLETED
    assert "仅核对材料清单" in rt.state.messages[0]["content"]
    assert "calculate_fft_spacing" not in [r.name for r in rt.state.tool_history]
