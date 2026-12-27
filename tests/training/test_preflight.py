import json
from collections import Counter, defaultdict
from copy import deepcopy

import pytest

from labmate.revisions import classify, parse
from labmate.training.cold_data import examples, prepare
from labmate.training.curriculum import VARIANTS, check_bank, item
from labmate.training.data import dump, sha
from labmate.training.env import Environment
from labmate.training.quality import canonical, inspect_record, isolation
from labmate.training.runner import replay, rollout
from posttrain.cold import read_data
from posttrain.cold_eval import calls, score


def test_bank():
    manifest = check_bank()
    assert manifest["counts"] == dict(train=504, dev=72, test=144)
    families = defaultdict(set)
    split = {}
    for uid in manifest["ids"]:
        g = item("oracle", uid)
        families[g["family"]].add(g["category"])
        assert split.setdefault(g["family"], g["split"]) == g["split"]
        assert bool(item("responses", uid)) == (g["category"] == "resume")
    assert Counter(split.values()) == dict(train=42, dev=6, test=12)
    assert all(v == set(VARIANTS) for v in families.values())
    assert len({sha(item("visible", u)) for u in manifest["ids"]}) == 720
    assert not isolation()
    assert canonical("a=12; // x") == canonical("a = 34; /* y */")


@pytest.mark.parametrize(
    "key",
    [
        "ds-17-exercise",
        "dsp-12-exercise",
        "mcu-08-resume",
        "mcu-12-resume",
        "mcu-12-static",
        "mcu-17-two_part",
        "mcu-19-exercise",
        "ds-00-conflict",
        "dsp-01-conflict",
        "mcu-02-conflict",
        "ds-03-history",
        "dsp-05-injection",
        "mcu-06-foreign",
        "ds-01-prediction",
    ],
)
def test_replay_and_gate(key):
    r = rollout("lab61-" + key, seed=611)
    assert replay(r)
    assert inspect_record(r, check_bank()["checksum"]) == "eligible"
    if key.endswith("conflict"):
        assert r["reason"] == "waiting_for_user"
    if key.endswith("resume"):
        assert r["score"]["recovered"] and r["reason"] == "completed"
    assert "ISOLATION_CANARY" not in dump(r["steps"])


def test_instruction_and_results():
    assert classify("答案：判断采样是否连续。") == "exercise"
    assert classify("答案：判断采样是否连续？") == "question"
    assert classify("答案：判断采样是否连续，尚未实测。") == "negation"
    assert parse("本次实测：计数增加一次。", 1).kind == "answer"
    assert parse("请增加一次测量。", 1).kind == "add"
    assert parse("本次实测：更正为常亮。", 1).kind == "correct"


def test_private_query():
    with Environment() as env:
        env.reset("lab61-mcu-17-two_part")
        obs, *_ = env.step(dict(name="search_knowledge", arguments={"query": "13911112222"}))
        assert "13911112222" not in dump(obs)
        assert env.record["steps"][-1]["action"][0]["name"] == "invalid_action"


def test_single_turn_no_future():
    r = rollout("lab61-dsp-01-resume", seed=611)
    rows = list(examples(r))
    assert rows[0]["kind"] == "list_materials"
    assert rows[-1]["kind"] == "ask_user"
    assert item("responses", r["task_id"])["response"] not in dump(rows)
    assert all("required_files" not in dump(row["messages"]) for row in rows)
    assert any(len(x["messages"][-1]["tool_calls"]) > 1 for x in rows)
    assert json.loads(rows[0]["messages"][1]["content"])["history"] == []


def test_tamper_and_forgery():
    r = rollout("lab61-mcu-01-complete")
    check = check_bank()["checksum"]
    r["split"] = "test"
    with pytest.raises(ValueError, match="修改"):
        inspect_record(r, check)
    r["split"] = "train"
    step = next(x for x in r["steps"] if x["action"][0]["name"] == "generate_draft")
    msg = step["messages"][1]
    data = json.loads(msg["content"])
    next(x for x in data["data"]["draft"] if x["kind"] == "本次记录")["text"] = "编造"
    msg["content"] = dump(data)
    r["hash"] = sha({k: v for k, v in r.items() if k != "hash"})
    assert inspect_record(r, check) == "unsupported_observation"
    with pytest.raises(ValueError):
        replay(r)


@pytest.mark.parametrize(
    "body",
    [
        '{"name":"a","arguments":[]}',
        '{"name":"a","name":"b","arguments":{}}',
        '{"name":"a","arguments":{"value":NaN}}',
        "[]",
        "invalid",
    ],
)
def test_strict_decode(body):
    assert calls("<tool_call>" + body + "</tool_call>") == []


def test_generation_metrics():
    function = {"name": "ask_user", "arguments": {"question": "请补充记录"}}
    row = {"kind": "ask_user", "messages": [{"tool_calls": [{"function": function}]}]}
    text = "<tool_call>" + dump(function) + "</tool_call>"
    assert score(row, text)["exact"]
    wrong = score(row, text.replace("请补充记录", "看不到"))
    assert wrong["selected"] and not wrong["exact"]
    assert not score(row, "说明" + text)["parsed"]
    assert not score(row, text + text)["selected"]


def test_cold_isolation(tmp_path):
    with pytest.raises(ValueError, match="正"):
        prepare(tmp_path, tmp_path / "out", 0)
    row = next(examples(rollout("lab61-ds-01-complete")))
    other = deepcopy(row)
    other.update(task="distinct", episode="different")
    other["messages"][1]["content"] = "other"
    m = dict(source="rules", episodes={r["task"]: r["episode"] for r in (row, other)}, hashes={})
    for split, x in [("train", row), ("dev", other)]:
        (tmp_path / (split + ".jsonl")).write_text(dump(x), "utf8")
        m["hashes"][split] = sha([x])
    (tmp_path / "manifest.json").write_text(dump(m), "utf8")
    with pytest.raises(ValueError, match="来源重叠"):
        read_data(tmp_path)
    (tmp_path / "train.jsonl").write_text("{}", "utf8")
    with pytest.raises(ValueError, match="不完整"):
        read_data(tmp_path)


def test_segment_gate_checks_latest_draft():
    from labmate.training.distill import segments
    from posttrain.audit import inspect_segment

    row = next(segments(rollout("lab61-dsp-01-complete")))
    actions, decisions = inspect_segment(row)
    assert actions[-1] == "validate_citations" and len(decisions) == sum(row["loss_mask"])
    msg = row["messages"][-1]
    response = json.loads(msg["content"])
    response["data"]["valid_ids"] = []
    msg["content"] = dump(response)
    with pytest.raises(ValueError, match="引用未覆盖"):
        inspect_segment(row)


def test_shared_context_mask():
    from posttrain.audit import mask_decisions

    row = {"loss_mask": [0, 1, 0, 1, 0]}
    split = {"first": "A"}
    vec = mask_decisions(row, [("first", "A"), ("other", "B")], split)
    assert vec["loss_mask"] == [0, 0, 0, 1, 0]
    assert sum(row["loss_mask"]) == 2
    with pytest.raises(ValueError, match="不同目标"):
        mask_decisions(row, [("first", "B"), ("other", "B")], split)


def test_student_uses_visible_context():
    from labmate.training.student import prompt

    r = rollout("lab61-mcu-14-complete")
    for row in examples(r):
        current = {**r, "steps": r["steps"][: row["turn"] - 1]}
        assert prompt(current) == row["messages"][:2]


def test_student_failure_replay(tmp_path):
    from labmate.training.student import play

    def invalid(batch):
        assert all("required_files" not in dump(messages) for messages in batch)
        return [[] for _ in batch]

    results = play(invalid, tmp_path, "invalid-test", "test")
    assert len(results) == 6 and all(not x["passed"] for x in results)
    assert (tmp_path / "episodes.jsonl").is_file()


def test_recovery_sequence():
    import random

    from labmate.training.sequence import keep, phase
    from posttrain.cold import epoch_order

    rows = list(examples(rollout("lab61-ds-03-resume"), include_resumed=True))
    assert rows[0]["kind"] == "list_materials" and phase(rows[0]) == 1
    after = next(x for x in rows if x["resumed"])
    after_input = json.loads(after["messages"][1]["content"])
    assert item("responses", after["task"])["response"] in after_input["task"]
    assert not after_input["files"] and not after_input["history"]
    known = {}
    assert keep(after, known) and not keep(after, known)
    modified = deepcopy(after)
    modified["messages"][-1]["tool_calls"][0]["function"]["name"] = "generate_draft"
    with pytest.raises(ValueError, match="不同动作"):
        keep(modified, known)
    staged = [dict(r, phase=phase(r)) for r in rows]
    epoch_order(staged, random.Random(611), True)
    assert sorted({r["phase"] for r in staged}) == [1, 2, 3, 4]
    assert [r["phase"] for r in staged] == sorted(r["phase"] for r in staged)
    with pytest.raises(ValueError, match="四阶段"):
        epoch_order(rows, random.Random(611), True)
