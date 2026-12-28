import pytest

from labmate.training.grpo import episode, plan, run, save
from posttrain.grpo import advantages


def test_relative():
    assert advantages([0.5] * 4) == [0] * 4
    a = advantages([0.1, 0.6, 0.8, 0.1])
    assert sum(a) == pytest.approx(0)
    assert sum(x * x for x in a) == pytest.approx(4)
    assert a[2] > a[1] > a[0] == a[3]


@pytest.mark.parametrize("scores", [[0], [1.1, 0.2], [float("nan"), 1], [-1, 1]])
def test_invalid_scores(scores):
    with pytest.raises(ValueError):
        advantages(scores)


def test_training_split():
    cfg = plan(10, 4, 702, 2, 0.0001)
    assert len(set(cfg["tasks"])) == 10
    assert len(cfg["dev"]) == 6
    with pytest.raises(ValueError):
        plan(1, 1, 702, 2, 0.0001)


def test_policy_has_no_oracle():
    def send(op, **kw):
        assert op == "act"
        assert set(kw["row"]) == {"messages", "options"}
        return {"choice": 999}

    with pytest.raises(ValueError, match="动作越界"):
        episode(send, "lab64-mcu-01-static", 1, True)


def test_resume_config(tmp_path):
    (tmp_path / "adapter").mkdir()
    for f in ("adapter_model.safetensors", "adapter_config.json"):
        (tmp_path / "adapter" / f).write_bytes(b"fixture")
    save(tmp_path / "progress.json", dict(config={}, groups=[]))
    with pytest.raises(ValueError, match="训练配置"):
        run(tmp_path, tmp_path, plan(1, 4, 702, 1, 0.0001), True)
