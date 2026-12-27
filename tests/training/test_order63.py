"""使用内存构造的极小回执验证对照逻辑，不读取本机训练目录。"""

import json
from pathlib import Path

import pytest

from posttrain import order63 as order
from posttrain.cold_eval import score


def save(path, data):
    path.write_text(json.dumps(data), "utf8")


def example(task, phase, kind, family):
    action = dict(name=kind, arguments={"query": "fft"} if phase == 2 else {})
    return dict(
        task=task,
        turn=1,
        family=family,
        episode=order.key(task),
        phase=phase,
        kind=kind,
        resumed=phase == 4,
        messages=[
            dict(role="system", content="测试"),
            dict(role="user", content=task),
            dict(role="assistant", tool_calls=[dict(function=action)] * (2 if phase == 3 else 1)),
        ],
    )


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "source"
    folder.mkdir()
    manifest = dict(source="rules", dataset="synthetic", audit="checked", episodes={}, hashes={})
    for split, n in (("train", 10), ("dev", 3)):
        rows = []
        for phase, kinds in enumerate((5, 2, 1, 6), 1):
            for k in range(kinds):
                for i in range(n):
                    row = example(f"{split}-{phase}-{k}-{i}", phase, f"tool{k}", f"{split}-{i}")
                    manifest["episodes"][row["task"]] = row["episode"]
                    rows.append(row)
        manifest["hashes"][split] = order.key(rows)
        (folder / f"{split}.jsonl").write_text("\n".join(map(json.dumps, rows)), "utf8")
    save(folder / "manifest.json", manifest)
    bank = tmp_path / "bank.json"
    save(bank, dict(checksum="synthetic", ids=list(manifest["episodes"])))
    monkeypatch.setattr(order, "BANK", bank)
    return folder


def test_sample(source, tmp_path):
    dest = tmp_path / "first"
    train, dev = order.prepare(source, dest)
    assert (len(train), len(dev)) == (90, 22)
    assert (train, dev) == tuple(order.prepare(source, tmp_path / "second"))
    assert len({(r["phase"], r["kind"], r["family"]) for r in train}) == 90
    assert not {r["family"] for r in train} & {r["family"] for r in dev}
    with pytest.raises(FileExistsError):
        order.prepare(source, dest)
    (dest / "dev.jsonl").write_text("", "utf8")
    with pytest.raises(ValueError, match="不完整"):
        order.prepare(source, dest, True)


def test_reject_source(source, tmp_path):
    path = source / "manifest.json"
    save(path, dict(order.load(path), source="teacher"))
    with pytest.raises(ValueError, match="规则示范"):
        order.prepare(source, tmp_path / "exp")


def test_quota_and_phase():
    rows = [example(str(i), 1, "list_materials", "same") for i in range(2)]
    with pytest.raises(ValueError, match="独立来源"):
        order.select(rows, 2)
    rows[0]["phase"] = 2
    with pytest.raises(ValueError, match="阶段"):
        order.select(rows, 1)


def test_exact_requires_arguments():
    row = example("dev", 2, "search_knowledge", "d")
    detail = score(row, '<tool_call>{"name":"search_knowledge","arguments":{}}</tool_call>')
    result = dict(parsed=1, selected=1, exact=0, count=1, details=[detail])
    assert order.summarize(result, [row])["phases"][2]["exact"] == 0
    with pytest.raises(ValueError, match="汇总"):
        order.summarize(dict(result, exact=1), [row])
    with pytest.raises(ValueError):
        order.summarize(result, [row, row])


def test_resume_and_compare(source, tmp_path, monkeypatch):
    dest = tmp_path / "exp"
    calls = []

    def offline(cmd, check):
        assert check
        calls.append(cmd[2])
        if cmd[2] == "posttrain.cold":
            folder = order.RUNS / cmd[cmd.index("--run-id") + 1]
            (folder / "adapter-2").mkdir(parents=True)
            (folder / "adapter-2/adapter_model.safetensors").write_bytes(b"test fixture")
            save(
                folder / "metrics.json",
                dict(
                    model=order.MODEL,
                    revision=order.REV,
                    source="rules",
                    seed=631,
                    epochs=2,
                    train=90,
                    dev=22,
                    steps=[[1, 2]] * 180,
                    delta=1,
                    trainable=10,
                    tokens=90,
                    supervised=50,
                    reload_loss=1,
                    reference_loss=1,
                    dev_before=1,
                    dev_after=0.5,
                    staged="--staged" in cmd,
                    manifest=order.digest(dest / "manifest.json"),
                ),
            )
        else:
            folder = Path(cmd[cmd.index("--run") + 1])
            details = [score(row, "") for row in order.read_data(dest)[1]]
            result = dict(details=details, count=22, parsed=0, selected=0, exact=0)
            save(
                folder / "order_eval.json",
                dict(
                    metrics=order.digest(folder / "metrics.json"),
                    adapter=order.digest(folder / "adapter-2/adapter_model.safetensors"),
                    base=result,
                    sft=result,
                ),
            )

    monkeypatch.setattr(order.subprocess, "run", offline)
    report = order.run(source, dest)
    assert report["updates_per_run"] == 180 and report["random"]["exact"] == 0
    assert calls == ["posttrain.cold", "posttrain.cold_eval"] * 2
    assert order.run(source, dest, True) == report and len(calls) == 4
    runs = {k: Path(v) for k, v in order.load(dest / "runs.json").items()}
    with pytest.raises(ValueError, match="配置"):
        order.compare(dest, dict(runs, staged=runs["random"]))
    path = runs["staged"] / "order_eval.json"
    audit = order.load(path)
    save(path, dict(audit, base=dict(audit["base"], count=1)))
    with pytest.raises(ValueError, match="基线"):
        order.compare(dest, runs)
    save(path, dict(audit, adapter="other"))
    with pytest.raises(ValueError, match="权重"):
        order.compare(dest, runs)
    path = runs["staged"] / "metrics.json"
    save(path, dict(order.load(path), steps=[]))
    with pytest.raises(ValueError, match="预算"):
        order.compare(dest, runs)
