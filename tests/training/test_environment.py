import json

import pytest
from fastapi.testclient import TestClient

from labmate.api.app import create_app
from labmate.training.data import check, dump
from labmate.training.env import Environment, contracts
from labmate.training.reward import verify
from labmate.training.runner import export, group, replay, rollout, write


def test_data():
    assert check()["counts"] == {"train": 57, "dev": 18, "test": 18}
    assert len(contracts()) == 11
    assert all(t["parameters"] and t["output"] for t in contracts())


def test_isolation():
    with Environment() as a, Environment() as b:
        x, _ = a.reset("dsp-fft-normal")
        b.reset("mcu-led-normal")
        assert "required_files" not in dump(x) and "spacing_hz" not in dump(x["messages"])
        assert a.lib.db != b.lib.db
        key = next(iter(a.lib.docs))
        obs, *_ = b.step(dict(name="read_evidence", arguments={"document_id": key}))
        assert "unknown_document" in str(obs)
        old = a.root
        a.reset("dsp-fft-normal")
        assert not old.exists() and not a.rt.state.evidence


def test_invalid_and_repeat():
    with Environment() as e:
        e.reset("mcu-led-normal")
        for a in [None, {"name": "read_evidence", "arguments": {"limit": -2}}, {"name": "bogus"}]:
            obs, reward, *_ = e.step(a)
            assert reward == 0 and not json.loads(obs["messages"][-1]["content"])["ok"]
        assert e.done and not e.record["score"]["passed"]
        e.reset("mcu-led-normal")
        for _ in range(3):
            e.step({"name": "list_materials"})
        assert "repeated_action" in e.record["errors"]


def test_timeout_and_limits():
    for kwargs in ({"timeout": 1e-10}, {"max_steps": 1}):
        with Environment(**kwargs) as e:
            e.reset("dsp-fft-normal")
            _, r, t, tr, _ = e.step({"name": "list_materials"})
            assert tr and not t and r == 0
            with pytest.raises(RuntimeError):
                e.step(None)


@pytest.mark.parametrize(
    "uid",
    [
        "dsp13-dispute",
        "dsp13-corrected",
        "mcu-led-still",
        "ds-sort-conflict",
        "ds-bfs-foreign",
        "ds-search-complexity",
        "mcu-sleep-scope",
    ],
)
def test_real_tools(uid):
    r = rollout(uid)
    assert replay(json.loads(dump(r))) and r["score"]["passed"]
    if uid == "dsp13-corrected":
        assert r["score"]["numeric"] and r["score"]["recovered"]
        assert any(t["intermediate"] == "waiting_for_user" for t in r["steps"])
    if uid == "mcu-led-still":
        assert r["reason"] == "waiting_for_user"


def test_scoring_and_restore():
    r = rollout("dsp-fft-normal")
    with Environment() as env:
        env.restore({**r, "steps": r["steps"][:3]})
        mid = env.record["score"]
        assert 0 < mid["reward"] < r["score"]["reward"] and not mid["passed"]
        env.restore(r)
        s = env.rt.state
        s.draft[0]["evidence_ids"] = ["made-up"]
        assert verify(r["task_id"], s, True)["reward"] == 0
    r["steps"][0]["messages"] = []
    with pytest.raises(ValueError):
        replay(r)


def test_group_and_export(tmp_path):
    records, adv = group("mcu-led-normal")
    assert len({r["episode_id"] for r in records}) == 4 and adv == [0] * 4
    bad = rollout("mcu-led-normal", max_steps=1)
    counts = export([records[0], records[0], bad], tmp_path / "out")
    assert counts == dict(teacher=0, offline=1, hard=1, excluded=0)
    row = json.loads((tmp_path / "out/offline.jsonl").read_text("utf8"))
    assert row["loss_mask"] == [int(m["role"] == "assistant") for m in row["messages"]]
    write(tmp_path / ".labmate/training" / ("a" * 32) / "episodes.jsonl", records)
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        data = client.get("/api/training").json()
        assert len(data) == 4 and "messages" not in data[0]


def test_mock_and_gate():
    assert rollout("dsp-fft-normal", provider="mock")["score"]["numeric"]
    with pytest.raises(PermissionError):
        rollout("dsp-fft-normal", provider="teacher")


def test_negative_pool_is_not_training_data(tmp_path):
    r = rollout("ds-recursion-citation")
    assert not r["score"]["passed"] and r["score"]["reward"] == 0
    assert export([r], tmp_path)["hard"] == 1
    assert not (tmp_path / "teacher.jsonl").read_text("utf8")


def test_hallucination_leakage_and_no_progress():
    r = rollout("mcu-led-normal")
    with Environment() as env:
        env.restore(r)
        s = env.rt.state
        s.draft.append(dict(kind="分析", text="观察到正常闪烁", evidence_ids=list(s.evidence)[:1]))
        assert verify(r["task_id"], s, True)["reward"] == 0
        s.draft.pop()
        next(iter(s.evidence.values())).course_id = "ds"
        assert "cross_course" in verify(r["task_id"], s, True)["violations"]
        env.reset("mcu-led-normal")
        _, reward, _, _, info = env.step(
            {"name": "ask_user", "arguments": {"question": "请重新上传全部资料"}}
        )
        assert not info["score"]["passed"] and reward == 0


def test_all_eleven_executed():
    used = set()
    for task in ["mcu-led-still", "dsp-fft-normal"]:
        r = rollout(task)
        for turn in r["steps"]:
            for call, result in zip(turn["action"], turn["messages"][1:], strict=True):
                if json.loads(result["content"])["ok"]:
                    used.add(call["name"])
    assert used == {t["name"] for t in contracts()}
