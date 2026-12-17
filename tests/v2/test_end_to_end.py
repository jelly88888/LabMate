"""合成材料和协议响应验证，所有服务访问都拦截在本机。"""

import json
from pathlib import Path

import httpx
import pytest

from labmate import commands
from labmate.config import Settings
from labmate.course import courses
from labmate.knowledge import Library
from labmate.models import Status
from labmate.providers.multimodal import MultiProvider
from labmate.session import Session

ROOT = Path(__file__).resolve().parents[2]


def test_local_cache_redacts_credentials(tmp_path):
    folder = prepare(tmp_path)
    (folder / "config.yaml").write_text(
        "api_key: dummy-value-for-test\nnote: synthetic-credential", encoding="utf8"
    )
    library = Library(tmp_path, courses()["mcu"], "01", secret="synthetic-credential")
    blob = library.db.read_bytes()
    assert b"dummy-value-for-test" not in blob and b"synthetic-credential" not in blob
    assert any("[REDACTED]" in part.content for part in library.parts.values())


def prepare(tmp_path, course="mcu"):
    source = ROOT / "examples" / "v2" / course / "jobs" / "01"
    dest = tmp_path / "courses" / course / "jobs" / "01"
    dest.mkdir(parents=True)
    for item in source.iterdir():
        (dest / item.name).write_bytes(item.read_bytes())
    return dest


def test_native_session_and_nonfixed_order(tmp_path):
    prepare(tmp_path, "ds")
    lib = Library(tmp_path, courses()["ds"], "01")
    calls = []

    def response(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            chosen = [("search_knowledge", {"query": "运行结果"})]
        elif len(calls) == 2:
            chosen = [("list_materials", {})]
        elif len(calls) == 3:
            docs = json.loads(body["messages"][-1]["content"])["data"]["documents"]
            chosen = [("read_evidence", {"document_id": d["document_id"]}) for d in docs]
        else:
            chosen = [
                (
                    [
                        "check_requirements",
                        "check_conflicts",
                        "generate_draft",
                        "validate_citations",
                    ][len(calls) - 4],
                    {},
                )
            ]
        items = [
            {
                "id": f"{len(calls)}_{i}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for i, (name, args) in enumerate(chosen)
        ]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": items,
                            "reasoning_content": "PRIVATE_INTERNAL_FIELD",
                        }
                    }
                ],
                "usage": {"total_tokens": 10},
            },
        )

    settings = Settings(
        model="test", api_key="not-a-real-credential", base_url="https://example.invalid"
    )
    provider = MultiProvider(settings, confirmed=True, transport=httpx.MockTransport(response))
    rt = Session(tmp_path, lib, "核查", settings=settings, provider=provider)
    s = rt.run()
    assert s.status == Status.COMPLETED and s.token_usage == {"total_tokens": 70}
    assert [h.name for h in s.tool_history][:2] == ["search_knowledge", "list_materials"]
    assert [m["tool_call_id"] for m in calls[3]["messages"][-3:]] == ["3_0", "3_1", "3_2"]
    for path in rt.store.path.iterdir():
        text = path.read_text("utf8")
        assert "PRIVATE_INTERNAL_FIELD" not in text and "not-a-real-credential" not in text


def test_cancel_online(tmp_path, monkeypatch):
    prepare(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LABMATE_API_KEY", "offline-placeholder")
    monkeypatch.setenv("LABMATE_MODEL", "testing")
    monkeypatch.setattr(commands, "line", lambda _: "N")
    monkeypatch.setattr(commands, "MultiProvider", lambda *a, **kw: pytest.fail("不得在线发送"))
    assert commands.execute(["run", "--course", "mcu", "--job", "01", "--online"]) == 2
    assert not (tmp_path / "runs").exists()


def test_statement_and_selected_question(tmp_path):
    dest = prepare(tmp_path)
    with (dest / "实验指导书.md").open("a", encoding="utf8") as f:
        f.write("\n本章习题\n1. 解释驱动方式\n2. 解释中断\n")
    s = Session(
        tmp_path,
        Library(tmp_path, courses()["mcu"], "01"),
        "完成单片机实验一和本章习题1。我实测 LED 常亮。",
    ).run()
    assert [c.kind for c in s.conflicts] == ["led"]
    assert any("解释驱动方式" in r.description for r in s.task_requirements)
    assert not any("解释中断" in r.description for r in s.task_requirements)
    assert s.status == Status.WAITING


def test_refusal_to_infer_from_unknown_answer(tmp_path):
    prepare(tmp_path)
    lib = Library(tmp_path, courses()["mcu"], "01")
    state = Session(tmp_path, lib, "检查").run()
    updated = Session(tmp_path, lib, "检查", previous=state, answer="我不知道，暂未实测").run()
    assert updated.status == Status.WAITING and len(updated.completed_requirements) == 1
