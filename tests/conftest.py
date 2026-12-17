import json
from pathlib import Path

import pytest

from labmate.materials import Catalog
from labmate.models import AgentState, Reply, ToolCall
from labmate.registry import Context
from labmate.tools import default_registry

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def task(tmp_path):
    folder = tmp_path / "task"
    folder.mkdir()
    (folder / "要求.md").write_text("教师要求：核对最终结果。", encoding="utf-8")
    return folder


@pytest.fixture
def invoke(task):
    cat = Catalog(task, "CS")
    ctx = Context(
        AgentState(course_id="CS", user_goal="检查", available_files=list(cat.files.values())), cat
    )
    reg = default_registry()

    def call(name, **kwargs):
        return reg.invoke(ctx, make(name, **kwargs))

    return call


def make(name, cid="c1", **params):
    return ToolCall(id=cid, name=name, arguments=json.dumps(params, ensure_ascii=False))


def turn(*calls):
    return Reply(calls=list(calls))


def submit(ref="E0001"):
    return make(
        "submit_review",
        "submit",
        verdict="insufficient",
        requirements=[],
        findings=[dict(category="unconfirmed", text="待确认", evidence_ids=[ref])],
        missing_materials=["补充输出"],
    )
