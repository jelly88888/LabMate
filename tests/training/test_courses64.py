import pytest

from labmate.training.courses64 import check_bank
from labmate.training.data import case
from labmate.training.quality import inspect_record
from labmate.training.release64 import audit
from labmate.training.runner import replay, rollout
from scripts.course_profile import profile


def test_only_topic_counts(tmp_path):
    (tmp_path / "private.md").write_text("实验总结" + "保密内容" + "频谱", "utf8")
    (tmp_path / "other.py").write_text("raise RuntimeError('按键')", "utf8")
    (tmp_path / "skip.env").write_text("复杂度", "utf8")
    assert profile(tmp_path) == {"有效": 2, "总结": 1, "频谱": 1, "按键": 1}


def test_cross_bank():
    assert audit() == dict(families=dict(train=75, dev=12, test=21), tasks=1296)
    m = check_bank()
    assert m["counts"] == dict(train=396, dev=72, test=108)
    assert len(m["ids"]) == 576
    assert all("status" not in case("visible", uid) for uid in m["ids"])


@pytest.mark.parametrize(
    "uid", ["lab64-mcu-00-resume", "lab64-dsp-03-foreign", "lab64-ds-02-two_part"]
)
def test_course_rollout(uid):
    r = rollout(uid)
    assert replay(r)
    assert inspect_record(r, check_bank()["checksum"]) == "eligible"
    assert r["split"] == "train" and r["provider"] == "rules"
