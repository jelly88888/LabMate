import json
from types import SimpleNamespace

import pytest

from labmate.draft import claims_observation, supported_numbers
from labmate.training.collect import PILOT, plan
from labmate.training.data import load, sha
from labmate.training.distill import build, fingerprint, segments
from labmate.training.env import PROFILE, Environment
from labmate.training.runner import replay, rollout


def source(text, course="dsp"):
    return SimpleNamespace(
        content=text, source_type="source_code", course_id=course, metadata={}, evidence_id="E"
    )


@pytest.mark.parametrize(
    "text,expected",
    [
        ("fs=500 Hz", True),
        ("采样率为500 Hz", True),
        ("频率间隔500 Hz", False),
        ("fs=50 Hz", False),
        ("fs=500 kHz", False),
        ("FFT按全长20822点", True),
        ("FFT按全长500点", False),
        ("时域显示前500点", True),
        ("时域显示前20822点", False),
    ],
)
def test_number_roles(text, expected):
    assert supported_numbers(text, [source("fs=500;N=20822;plot(x(1:500));Y=fft(x);")]) == expected


def test_conflicting_rate_and_delay():
    assert not supported_numbers("fs=500 Hz", [source("fs=500;fs=200;")])
    assert not supported_numbers("fs=500 Hz", [source("% fs=500;")])
    assert not supported_numbers("fs=500 Hz", [source("fs=500;", "mcu")])
    assert supported_numbers("每500 ms 取反", [source("delay_ms(500);", "mcu")])
    assert not supported_numbers("周期500 ms", [source("delay_ms(500);", "mcu")])


def test_negation_scope():
    assert not claims_observation(
        "不能据此认定板上持续闪烁，实际现象仍待本次实测记录补充。", "持续闪烁|实测"
    )
    assert not claims_observation(
        "不能据此认定 LED 实际持续闪烁；需补充本次板上实测记录。", "持续闪烁|实测"
    )
    assert claims_observation("无法证明持续闪烁，但实测显示正常闪烁。", "持续闪烁|实测")


def test_train_only_plan():
    plan(PILOT, "primary", 1, 0, 500000)
    test = next(k for k, v in load("oracle").items() if v["split"] == "test")
    for tasks in [[test], PILOT[:1] * 2, []]:
        with pytest.raises(ValueError):
            plan(tasks, "primary", 1, 0, 500000)


def test_profile_replay_and_correction():
    r = rollout("dsp13-corrected")
    with Environment(profile=PROFILE) as e:
        e.reset(r["task_id"])
        for step in r["steps"]:
            e.step(step["action"])
        updated = e.snapshot()
    assert replay(updated)
    a, b = segments(updated)
    assert (
        b["messages"][: len(updated["steps"][a["end_turn"] - 1]["next_input"])]
        == updated["steps"][a["end_turn"] - 1]["next_input"]
    )
    assert sum(a["loss_mask"]) + sum(b["loss_mask"]) == updated["step_count"]
    assert all(
        not mask or msg["role"] == "assistant"
        for msg, mask in zip(b["messages"], b["loss_mask"], strict=True)
    )


def test_offline_distinct_from_teacher(tmp_path):
    r = rollout("dsp-fft-normal")
    bad = rollout("mcu-led-normal", max_steps=1)
    report = build([r, r, bad], tmp_path / "out", {r["hash"]: "accept"})
    assert report["tiers"] == {"offline": 1, "duplicate": 1, "hard": 1}
    assert report["files"]["train"]["rows"] == 0
    with pytest.raises(ValueError):
        build([r], tmp_path / "wrong", {"x": "accept"})
    before = fingerprint(r)
    r["steps"][0]["action"][0]["arguments"] = " { } "
    assert before == fingerprint(r)


def test_denies_fake_success(tmp_path):
    r = rollout("dsp-fft-normal")
    r["steps"] = r["steps"][:2]
    r["step_count"] = 2
    r.pop("hash")
    r["hash"] = sha(r)
    with pytest.raises(ValueError):
        build([json.loads(json.dumps(r))], tmp_path / "fake")
