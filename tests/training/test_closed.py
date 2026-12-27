"""V0.6.2 的离线验证不访问教师 API，不要求安装 torch。"""

import json
from copy import deepcopy

import pytest

from labmate.training.closed import EXTRA
from labmate.training.collect import collect, plan
from labmate.training.curriculum import check_bank, item
from labmate.training.data import dump, sha
from labmate.training.env import Environment
from labmate.training.grounded import call, request, training_episode, view
from labmate.training.release62 import context_key, label
from labmate.training.repair import KINDS, MODELS, PROFILE, challenge, validate, verify
from labmate.training.runner import replay, write
from labmate.training.student import DEV, play
from labmate.training.teachers62 import ROLES, schedule
from posttrain.audit import inspect_segment
from posttrain.branch import branch, read, supervised


def test_scope():
    ids = [x for role in ROLES for x in schedule(role)["tasks"]]
    assert len(set(ids)) == 36
    assert all(item("oracle", k)["split"] == "train" for k in ids)
    assert all(item("oracle", "lab61-" + k)["split"] == "dev" for k in EXTRA + DEV)
    assert len(set(EXTRA + DEV)) == 18
    with pytest.raises(ValueError):
        plan(["lab61-dsp-14-static"], "primary", 1, 0, 100)
    cfg = schedule("kimi")
    cfg["dataset"] = "changed"
    with pytest.raises(ValueError, match="采集"):
        collect(cfg, "fixture")


def test_repair_not_dev():
    with pytest.raises(ValueError, match="训练题"), challenge("lab61-ds-15-complete", "bad_query"):
        pass


def sample(kind):
    uid = "lab61-ds-03-complete"
    with challenge(uid, kind) as (env, messages, source):
        assert not json.loads(messages[-1]["content"])["ok"]
        action = (
            call("inspect_code", document_id=source)
            if kind in ("unknown_id", "wrong_type")
            else call("search_knowledge", query=env.row["task"])
        )
        assert validate(env, [action], source, kind)
        s = env.record["steps"][-1]
        # 仅在隔离测试中构造契约输入，明确不送入采集目录。
        r = dict(
            schema="labmate.repair.v1",
            model=MODELS["primary"],
            profile=PROFILE,
            task=uid,
            kind=kind,
            source="teacher_repair",
            messages=messages + s["messages"],
            tools=env.observation["tools"],
            dataset=check_bank()["checksum"],
            usage={"total_tokens": 1},
            verified=True,
            action=s["action"],
            loss_mask=[0] * len(messages) + [1, 0],
        )
        r["hash"] = sha(r)
        return r


@pytest.mark.parametrize("kind", KINDS)
def test_repair_replay_and_labels(kind):
    r = sample(kind)
    assert verify(r)
    row = label(r)
    assert sum(row["loss_mask"]) == 1 and len(inspect_segment(row)[0]) == 1
    row["loss_mask"][-4] = 1
    with pytest.raises(ValueError, match="监督"):
        inspect_segment(row)
    with pytest.raises(ValueError, match="修改"):
        verify(r)
    r["hash"] = sha({k: v for k, v in r.items() if k != "hash"})
    with pytest.raises(ValueError, match="重放"):
        verify(r)


def test_repair_no_success_override():
    with challenge("lab61-dsp-03-complete", "wrong_type") as (env, _, source):
        assert not validate(env, [call("list_materials")], source, "wrong_type")
    r = sample("unknown_id")
    copy = deepcopy(r)
    copy["messages"][-2]["tool_calls"][0]["id"] = "different"
    assert context_key(r) == context_key(copy)


def test_branch_supervision():
    candidates = [[1, 2, 7, 4], [1, 2, 5, 6], [1, 9, 7, 4]]
    assert list(supervised(candidates, 1)) == [(1, [2, 9], 2), (2, [5, 7], 5)]
    assert list(supervised(candidates, 2)) == [(1, [2, 9], 9)]
    with pytest.raises(ValueError, match="前缀"):
        branch([[1], [1, 2]])


@pytest.mark.parametrize("style", ["raw", "receipt"])
def test_grounding(style):
    with Environment() as e:
        e.reset("lab61-ds-14-complete")
        start = request(e.record, style)
        assert set(start) == {"messages", "options"} and len(start["options"]) >= 7
        assert "score" not in dump(start) and "lab61-" not in dump(start)
        e.step(call("list_materials"))
        options = request(e.record, style)["options"]
        assert all(x in options for x in start["options"])
        assert any(len(batch) == 3 for batch in options)
        for batch in options:
            for a in batch:
                if a["name"] == "inspect_code":
                    assert view(e.record)["docs"][a["arguments"]["document_id"]].endswith(".c")
        e.step(call("validate_citations"))
        assert view(e.record)["history"] == ["list_materials"]
        assert "empty_draft" in dump(request(e.record, style))
        assert request(e.record, style) == request(
            dict(e.record, score={}, split="train", scenario="fake"), style
        )


def test_recovery_sequence_and_provenance(tmp_path):
    rows, r = training_episode("lab61-mcu-05-resume", 3)
    assert replay(r) and r["score"]["recovered"]
    assert 3 not in {x["turn"] for x in rows}
    after = next(x for x in rows if x["turn"] > 9)
    assert "实测" in dump(after["messages"]) and after["target"] == [call("list_materials")]
    records = [r]
    write(tmp_path / "episodes.jsonl", records)

    def save():
        (tmp_path / "actions.jsonl").write_text("".join(dump(row) + "\n" for row in rows), "utf8")
        (tmp_path / "manifest.json").write_text(
            dump(
                dict(
                    source="rules_replayed",
                    dataset=r["dataset"],
                    hash=sha(rows),
                    records=sha(records),
                )
            ),
            "utf8",
        )

    save()
    assert len(read(tmp_path)) == len(rows)
    rows[0]["target"] = [call("generate_draft")]
    save()
    with pytest.raises(ValueError, match="执行"):
        read(tmp_path)
    with pytest.raises(ValueError, match="训练题"):
        training_episode("lab61-mcu-14-resume")


def test_no_fallback_on_bad_policy(tmp_path):
    def invalid(reqs):
        return [[call("validate_citations")] for _ in reqs]

    result = play(invalid, tmp_path, "test", "fixture", inputs=request, cases=DEV[:2])
    assert all(not r["passed"] for r in result)
    assert all(r["reason"] == "failed" for r in result)


def test_decision_log_validation(tmp_path):
    from labmate.training.verify62 import verify_run

    log = []

    def predict(batch):
        actions = [[call("validate_citations")] for _ in batch]
        log.extend(
            dict(prompt=sha(x), choice=sha(y), candidates=len(x["options"]))
            for x, y in zip(batch, actions, strict=True)
        )
        return actions

    folder = tmp_path / "original"
    cases = play(predict, folder / "0", "test", "test", inputs=request)
    report = dict(
        group="original",
        cases=cases,
        style="receipt",
        passed=0,
        decisions=len(log),
        adapter=None,
        min_options=7,
    )
    (folder / "report.json").write_text(dump(report), "utf8")
    path = folder / "decisions.json"
    path.write_text(dump(log), "utf8")
    metrics = verify_run(tmp_path)["groups"]["original"]["metrics"]
    assert metrics["success"] == 0 and metrics["cost"] is None
    log[0]["choice"] = "fake"
    path.write_text(dump(log), "utf8")
    with pytest.raises(ValueError, match="选择日志"):
        verify_run(tmp_path)


def test_alias_round_trip_and_limits():
    from posttrain.branch import local_ids, resolve

    with Environment() as e:
        e.reset("lab61-ds-01-complete")
        e.step(call("list_materials"))
        source = request(e.record)
        untouched = deepcopy(source)
        visible, reverse = local_ids(source)
        assert source == untouched and len(reverse) == 3
        assert set(reverse) == {"F1", "F2", "F3"}
        assert set(reverse.values()) == set(view(e.record)["docs"])
        assert [resolve(x, reverse) for x in visible["options"]] == source["options"]
        with pytest.raises(KeyError):
            resolve([call("read_evidence", document_id="F999")], reverse)


def test_local_review_required(tmp_path):
    from labmate.training.distill import build as old_build
    from labmate.training.release62 import build
    from labmate.training.runner import rollout

    old = tmp_path / "old"
    old_build([rollout("mcu-led-still")], old)
    root = tmp_path / "teacher"
    r = sample("bad_query")
    write(root / "repair-primary" / "sample.json", [r])
    draft = build(root, old, {}, tmp_path / "draft")
    assert draft["files"]["candidate"]["rows"] == 1 and draft["files"]["train"]["rows"] == 0
    release = build(root, old, {r["hash"]: "accept"}, tmp_path / "ready")
    assert release["files"]["train"]["rows"] == 1
    row = json.loads((tmp_path / "ready" / "train.jsonl").read_text("utf8"))
    assert row["training_kind"] == "repair" and sum(row["loss_mask"]) == 1
    with pytest.raises(ValueError, match="复核"):
        build(root, old, {"other": "accept"}, tmp_path / "invalid")
    (old / "train.jsonl").write_text("[]", "utf8")
    with pytest.raises(ValueError, match="基线"):
        build(root, old, {}, tmp_path / "damaged")


def test_fixed_regression_scope(tmp_path):
    from labmate.training.curriculum import VARIANTS
    from labmate.training.student import REGRESSION

    gold = [item("oracle", "lab61-" + x) for x in REGRESSION]
    assert len({g["family"] for g in gold}) == 12
    assert {g["category"] for g in gold} == set(VARIANTS)
    assert {g["split"] for g in gold} == {"test"}
    with pytest.raises(ValueError, match="仅允许开发集"):
        play(None, tmp_path, "test", "test", cases=REGRESSION[:1])
    with pytest.raises(ValueError, match="固定测试"):
        play(None, tmp_path, "test", "test", cases=DEV[:1], regression=True)
    with pytest.raises(ValueError, match="训练题"):
        training_episode("lab61-" + REGRESSION[0])
