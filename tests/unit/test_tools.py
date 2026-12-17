import json
import os

import pytest
from conftest import make, submit

from labmate.materials import Catalog
from labmate.models import AgentState, ToolCall
from labmate.registry import Context, Registry, Tool
from labmate.tools import Empty, default_registry


def context(cat):
    return Context(
        AgentState(
            course_id=cat.course_id, user_goal="检查", available_files=list(cat.files.values())
        ),
        cat,
    )


def test_register_and_schema():
    reg = Registry()
    tool = Tool("test", "演示", Empty, lambda c, a: {"x": 1})
    reg.register(tool)
    assert reg.definitions()[0]["function"]["parameters"]["additionalProperties"] is False
    with pytest.raises(ValueError):
        reg.register(tool)
    assert len(default_registry().definitions()) == 8


def test_unknown(invoke):
    assert invoke("shell", cmd="echo").error == "unknown_tool"


@pytest.mark.parametrize(
    "args",
    [
        {"fft_points": 0},
        {"fft_points": "500"},
        {"fft_points": True},
        {"fft_points": 1.5},
        {"fft_points": 500, "path": "folder"},
        {},
    ],
)
def test_strict_validation(invoke, args):
    assert invoke("calculate_fft_spacing", sample_rate_hz=500, **args).error.startswith(
        "invalid_parameters"
    )


def test_fft(invoke):
    result = invoke("calculate_fft_spacing", sample_rate_hz=500, fft_points=20822)
    assert result.data["spacing_hz"] == pytest.approx(0.02401306, abs=1e-8)


@pytest.mark.parametrize("raw", ["{", '["F0001"]', '{"file_id":"F0001","file_id":"F0002"}'])
def test_malformed_json(task, raw):
    res = default_registry().invoke(
        context(Catalog(task, "cs")), ToolCall(id="1", name="read_text", arguments=raw)
    )
    assert res.error == "invalid_json"


@pytest.mark.parametrize("value", ["../private.txt", r"D:\data.txt", "F1000", "F0001/../F0002"])
def test_no_paths_or_forged_id(invoke, value):
    assert not invoke("read_text", file_id=value).ok


def test_read_evidence(invoke):
    assert invoke("list_files").data["files"][0]["file_name"] == "要求.md"
    data = invoke("read_text", file_id="F0001").data
    assert data["evidence"][0]["source_location"] == "L1-L1"
    assert data["evidence"] == invoke("search_materials", keyword="核对").data["evidence"]
    assert not invoke("read_source_code", file_id="F0001").ok


def test_evidence_must_come_from_read(task):
    ctx = context(Catalog(task, "CS"))
    reg = default_registry()
    reg.invoke(ctx, make("list_files"))
    assert reg.invoke(ctx, submit()).error == "invalid_evidence_id"
    reg.invoke(ctx, make("read_text", file_id="F0001"))
    assert reg.invoke(ctx, submit("E7777")).error == "invalid_evidence_id"
    assert reg.invoke(ctx, submit()).ok


def test_text_cannot_smuggle_fake_reference(invoke):
    invoke("read_text", file_id="F0001")
    body = json.loads(submit().arguments)
    body["findings"][0]["text"] = "见 [E9999]"
    assert invoke("submit_review", **body).error == "use_evidence_ids_field_only"


def test_cross_course_isolation(task, tmp_path):
    base = tmp_path / "courses"
    for name in ("A", "B"):
        (base / name).mkdir(parents=True)
        (base / name / "课件.md").write_text(f"参考材料 {name}", encoding="utf-8")
    with pytest.raises(ValueError):
        Catalog(task, "../B", base)
    with pytest.raises(ValueError):
        Catalog(base / "B", "A", base)
    ctx = context(Catalog(task, "A", base))
    found = default_registry().invoke(
        ctx, make("search_materials", keyword="参考材料", scope="course")
    )
    assert [e["content"] for e in found.data["evidence"]] == ["参考材料 A"]
    assert len(ctx.state.available_files) == 2


def test_modified_file_is_denied(task):
    cat = Catalog(task, "CS")
    (task / "要求.md").write_text("修改后的文件", encoding="utf-8")
    with pytest.raises(ValueError):
        list(cat.parts("F0001", "text"))


def test_hidden_and_hardlinked_files_excluded(task, tmp_path):
    (task / ".env.txt").write_text("hidden")
    private = tmp_path / "other.txt"
    private.write_text("external")
    os.link(private, task / "outside.txt")
    assert len(Catalog(task, "CS").files) == 1


def test_code_is_never_executed(task, tmp_path):
    target = tmp_path / "ran"
    program = f"open({str(target)!r}, 'w').close()"
    (task / "a.py").write_text(program, encoding="utf-8")
    cat = Catalog(task, "CS")
    assert list(cat.parts("F0001", "code"))[0][1] == program
    assert not target.exists()


def test_paging_assigns_only_visible_evidence(task):
    (task / "要求.md").write_text("a" * 1900 + "\n第二段", encoding="utf-8")
    ctx = context(Catalog(task, "cs"))
    reg = default_registry()
    page = reg.invoke(ctx, make("read_text", file_id="F0001", limit=1))
    assert len(ctx.state.evidence) == 1 and page.data["next_offset"] == 1
    rest = reg.invoke(ctx, make("read_text", file_id="F0001", offset=1))
    assert rest.data["next_offset"] is None
    assert len(ctx.state.evidence) == 3
