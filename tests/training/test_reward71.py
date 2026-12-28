import json
from copy import deepcopy

import pytest

from labmate.analysis import needs
from labmate.revisions import classify
from labmate.training.env import Environment
from labmate.training.reward71 import evaluate
from labmate.training.runner import replay, rollout


def test_scope():
    for text in ("任务1 只核验成绩记录删除程序片段。", "任务1 只核验数模查表输出程序片段。"):
        assert needs(text, None) == ["source_code"]
    assert needs("任务1 整理窗函数端点的实测记录。", None) == ["experiment_result"]
    assert needs("提交函数源代码和实测结果", None) == ["source_code", "experiment_result"]
    assert classify("答案：注意比较条件是否包含等号。") == "exercise"
    assert classify("是否完成运行？") == "question"
    assert classify("答案：尚未运行。") == "negation"


@pytest.mark.parametrize(
    "uid", ["lab64-ds-02-missing", "lab64-ds-00-exercise", "lab64-mcu-04-resume"]
)
def test_replay(uid):
    r = rollout(uid)
    assert replay(r)
    v = evaluate(r)
    assert v["passed"] and v["reward"] > 0.9
    assert v["clarification"] == (not uid.endswith("exercise"))
    assert v == evaluate(r)


def test_cap_and_early_stop():
    r = rollout("lab64-mcu-01-static")
    assert evaluate(r)["passed"]
    for key, value in (("numeric", False), ("violations", ["cross_course"])):
        bad = deepcopy(r)
        bad["score"][key] = value
        assert evaluate(bad)["reward"] == 0
        with pytest.raises(ValueError):
            replay(bad)
    with Environment(max_steps=1) as env:
        env.reset(r["task_id"])
        env.step({"name": "list_materials"})
        assert evaluate(env.snapshot())["reward"] == 0


def test_recovery_is_not_profitable():
    r = rollout("lab64-ds-05-record")
    with Environment() as env:
        env.reset(r["task_id"])
        env.step({"name": "search_knowledge", "arguments": {"query": "", "top_k": -1}})
        for step in r["steps"]:
            env.step(
                [dict(name=x["name"], arguments=json.loads(x["arguments"])) for x in step["action"]]
            )
        actual = env.snapshot()
        assert replay(actual)
        rating = evaluate(actual)
        assert rating["passed"] and rating["recovery_credit"] > 0
        assert rating["reward"] < evaluate(r)["reward"]


def test_no_progress_and_unnecessary_ask():
    with Environment() as env:
        env.reset("lab64-mcu-01-static")
        env.step({"name": "ask_user", "arguments": {"question": "请确认。"}})
        rating = evaluate(env.snapshot())
        assert not rating["passed"] and rating["reward"] <= 0.24
        assert rating["issues"]["unnecessary_ask"] + rating["issues"]["invalid"] > 0
