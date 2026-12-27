import json
import sys

import pytest

from labmate.training.distill import build
from labmate.training.runner import rollout
from posttrain.data import encode, read
from posttrain.run import compact, main, stats, verify_weights


def test_no_teachers_in_smoke(tmp_path):
    dest = tmp_path / "dataset"
    build([rollout("mcu-led-still")], dest)
    assert read(dest, "train") == []
    row = read(dest, "offline")[0]
    assert row["source"] == "rules"
    with pytest.raises(ValueError):
        read(dest, "hard")
    (dest / "offline.jsonl").write_text(json.dumps(row) + " ", "utf8")
    with pytest.raises(ValueError, match="校验"):
        read(dest, "offline")


def test_mask_validation():
    row = {"messages": [{"role": "system"}], "loss_mask": [1]}
    with pytest.raises(ValueError, match="非助手"):
        encode(None, row, 8192)
    with pytest.raises(ValueError, match="回执"):
        encode(None, dict(messages=[dict(role="tool", tool_call_id="bogus")], loss_mask=[0]), 8192)


def test_compact_preserves_labels():
    rows = [dict(input_ids=[100, 7, 100], labels=[-100, 7, 100])]
    assert compact(rows) == [7, 100]
    assert rows[0] == dict(input_ids=[1, 0, 1], labels=[-100, 0, 1])
    assert stats(rows)["supervised"] == 2


@pytest.mark.parametrize("mode", ["lora", "qlora"])
def test_explicit_training_gate(monkeypatch, mode):
    monkeypatch.setattr(sys, "argv", ["run", mode, "--data", "unknown"])
    with pytest.raises(SystemExit) as e:
        main()
    assert e.value.code == 2


def test_weight_index_fail_closed(tmp_path):
    (tmp_path / "model.safetensors.index.json").write_text("{}", "utf8")
    with pytest.raises(ValueError, match="索引"):
        verify_weights(tmp_path)
