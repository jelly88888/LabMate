import json
from pathlib import Path

import pytest

from labmate.training.data import load
from labmate.training.distill import partition
from labmate.training.expand import ROLES, prior, schedule
from posttrain.checkpoint import metadata
from posttrain.data import digest
from posttrain.run import indices


def test_stratified_queues():
    done = "ds-dfs-normal"
    audit = [{"task": done, "tier": "approved"}]
    q = schedule(audit)
    assert q == schedule(audit) and tuple(q) == ROLES
    all_tasks = [x for row in q.values() for x in row]
    assert len(set(all_tasks)) == len(all_tasks) == 56
    assert done not in all_tasks and "dsp13-corrected" in all_tasks
    assert all(load("oracle")[x]["split"] == "train" for x in all_tasks)
    assert max(map(len, q.values())) - min(map(len, q.values())) <= 1
    assert all(
        {load("visible")[x]["course"] for x in row} == {"ds", "dsp", "mcu"} for row in q.values()
    )


def test_frozen_validation_families():
    audit = [dict(family=k, tier="approved") for k in ["training", "holdout"]]
    extra = [str(i) for i in range(12)]
    families = ["training", "holdout", *extra]
    v = partition(families, audit, ["holdout"])
    assert len(v) == 2 and "holdout" in v and "training" not in v
    assert v == partition(reversed(families), audit, ["holdout"])
    with pytest.raises(ValueError):
        partition(extra, audit, ["holdout"])


def test_bad_baseline(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps(dict(dataset="wrong")), "utf8")
    (tmp_path / "audit.jsonl").write_text("{}", "utf8")
    with pytest.raises(ValueError):
        prior(tmp_path)


def test_resumed_shuffle_matches_epochs():
    def step(i):
        return indices(5, i, 3, 601)

    full = sum([step(i) for i in range(5)], [])
    assert all(sorted(full[j : j + 5]) == list(range(5)) for j in (0, 5, 10))
    assert full[6:] == step(2) + step(3) + step(4)


def test_state_and_binding(tmp_path: Path):
    state = tmp_path / "state.pt"
    state.write_bytes(b"fixture")
    cfg = {"dataset": "v1", "seed": 601}
    report = {"config": cfg, "trace": [{"step": 1}], "sha256": digest(state)}
    (tmp_path / "checkpoint.json").write_text(json.dumps(report), "utf8")
    assert metadata(tmp_path, cfg, 2) == [{"step": 1}]
    for wrong, steps in [({**cfg, "seed": 0}, 2), (cfg, 1)]:
        with pytest.raises(ValueError):
            metadata(tmp_path, wrong, steps)
    state.write_bytes(b"changed")
    with pytest.raises(ValueError):
        metadata(tmp_path, cfg, 2)


def test_coverage_in_validation():
    courses = {str(i): i % 3 for i in range(15)}
    old = [{"family": "0", "tier": "approved"}, {"family": "2", "tier": "approved"}]
    held = partition(courses, old, ["0"], courses)
    assert {courses[x] for x in held} == {0, 1, 2}
    assert "0" in held and "2" not in held
