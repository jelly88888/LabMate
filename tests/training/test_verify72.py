import pytest

from labmate.training.data import sha
from labmate.training.grounded import request
from labmate.training.reward71 import evaluate
from labmate.training.runner import rollout
from labmate.training.verify72 import check_row


def test_reject_wrong_visible_prompt_and_score():
    uid = "lab64-ds-05-record"
    r = rollout(uid)
    rating = evaluate(r)
    row = dict(record=r, rating=rating, reward=rating["reward"], passed=rating["passed"])
    row["policy"] = [dict(prompt="wrong", choice=0, branches=[]) for _ in r["steps"]]
    with pytest.raises(ValueError, match="决策"):
        check_row(row, uid)
    row["policy"][0].update(
        prompt=sha(request(dict(input=r["input"], steps=[]))),
        branches=[dict(token=101, allowed=[102, 103], position=3, old=0.0, reference=0.0)],
    )
    with pytest.raises(ValueError, match="概率"):
        check_row(row, uid)
    with pytest.raises(ValueError, match="奖励"):
        check_row(dict(row, reward=-1), uid)
