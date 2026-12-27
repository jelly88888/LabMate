"""仅对已质检的合成规则序列做等预算对照。训练记录和权重留在本机。"""

import argparse
import hashlib
import json
import math
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID, uuid4

from .cold import MODEL, REV, read_data
from .data import digest

SEED = 631
EPOCHS = 2
MODES = ("random", "staged")
RUNS = Path(".labmate/cold-runs")
BANK = Path(__file__).resolve().parents[1] / "evals/training/curriculum.json"


def load(path):
    return json.loads(path.read_text("utf8"))


def key(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def select(rows, n):
    """每种动作在同一阶段内每个任务族至多一例，恢复题单独分配配额。"""
    pools = defaultdict(list)
    for row in rows:
        calls = row["messages"][-1]["tool_calls"]
        first = calls[0]["function"]
        phase = 4 if row["resumed"] else 3 if len(calls) > 1 else 2 if first["arguments"] else 1
        if phase != row["phase"] or first["name"] != row["kind"]:
            raise ValueError("阶段或工具标签与训练目标不符")
        pools[(phase, row["kind"])].append(row)
    selected = []
    for group in sorted(pools):
        used = set()
        wanted = max(1, n // 3) if group[0] == 4 else n
        for row in sorted(pools[group], key=lambda r: key([SEED, r["task"], r["turn"]])):
            if row["family"] in used:
                continue
            selected.append(row)
            used.add(row["family"])
            if len(used) == wanted:
                break
        if len(used) != wanted:
            raise ValueError("独立来源不足")
    return selected


def prepare(source, dest, resume=False):
    original = load(source / "manifest.json")
    bank = load(BANK)
    if original["dataset"] != bank["checksum"] or not original.get("audit"):
        raise ValueError("需要指定合成任务库的质检序列")
    report = dict(
        source="rules",
        dataset=original["dataset"],
        episodes={},
        hashes={},
        phases={},
        parent=digest(source / "manifest.json"),
    )
    samples = {}
    for split, rows, n, counts in zip(
        ("train", "dev"), read_data(source), (9, 2), ([45, 18, 9, 18], [10, 4, 2, 6]), strict=True
    ):
        if not {x["task"] for x in rows}.issubset(bank["ids"]):
            raise ValueError("非本实验任务")
        sample = select(rows, n)
        phases = Counter(x["phase"] for x in sample)
        if phases != dict(enumerate(counts, 1)):
            raise ValueError("阶段配额不完整")
        report["episodes"].update({x["task"]: x["episode"] for x in sample})
        report["hashes"][split] = key(sample)
        report["phases"][split] = dict(phases)
        samples[split] = sample
    manifest = dest / "manifest.json"
    if resume:
        if load(manifest) != json.loads(json.dumps(report)):
            raise ValueError("来源或抽样与原实验不一致")
    else:
        dest.mkdir(parents=True, exist_ok=False)
        for split, sample in samples.items():
            with (dest / (split + ".jsonl")).open("x", encoding="utf8") as f:
                for x in sample:
                    f.write(json.dumps(x, ensure_ascii=False) + "\n")
        manifest.write_text(json.dumps(report, indent=2), "utf8")
    return read_data(dest)


def summarize(result, dev):
    """从逐题记录重算命中数，分开报告格式、调用顺序和含参数的完整命中。"""
    rows = result["details"]
    totals = Counter()
    phases = defaultdict(Counter)
    for row, expected in zip(rows, dev, strict=True):
        names = [c["function"]["name"] for c in expected["messages"][-1]["tool_calls"]]
        if (
            row["kind"] != expected["kind"]
            or row["parsed"] is not bool(row["names"])
            or row["selected"] is not (row["names"] == names)
            or type(row["exact"]) is not bool
            or (row["exact"] and not row["selected"])
        ):
            raise ValueError("逐题记录与工具目标不符")
        for bucket in (totals, phases[expected["phase"]]):
            bucket["count"] += 1
            for k in ("parsed", "selected", "exact"):
                bucket[k] += int(row[k])
    if any(result[k] != v for k, v in totals.items()):
        raise ValueError("汇总与逐题记录不一致")
    return {**totals, "phases": dict(phases)}


def validate_run(folder, mode, manifest, train, dev):
    m = load(folder / "metrics.json")
    expected = dict(
        model=MODEL,
        revision=REV,
        seed=SEED,
        source="rules",
        epochs=EPOCHS,
        train=train,
        dev=dev,
        manifest=manifest,
        staged=mode == "staged",
    )
    if any(m[k] != v for k, v in expected.items()) or len(m["steps"]) != train * EPOCHS:
        raise ValueError("训练配置或预算不符")
    if (
        not 0 < m["supervised"] <= m["tokens"]
        or not m["delta"] > 0
        or not math.isclose(m["reference_loss"], m["reload_loss"], rel_tol=0, abs_tol=1e-5)
    ):
        raise ValueError("监督、参数更新或复载异常")
    return {k: m[k] for k in ("trainable", "tokens", "supervised", "dev_before")}, m["dev_after"]


def compare(dest, runs):
    train, dev = read_data(dest)
    manifest = digest(dest / "manifest.json")
    report = dict(
        model=MODEL,
        revision=REV,
        source="rules",
        seed=SEED,
        epochs=EPOCHS,
        train=len(train),
        dev=len(dev),
        updates_per_run=len(train) * EPOCHS,
        manifest=manifest,
    )
    baseline = None
    for mode in MODES:
        folder = runs[mode]
        config, loss = validate_run(folder, mode, manifest, len(train), len(dev))
        ev = load(folder / "order_eval.json")
        if ev["metrics"] != digest(folder / "metrics.json") or ev["adapter"] != digest(
            folder / f"adapter-{EPOCHS}" / "adapter_model.safetensors"
        ):
            raise ValueError("评测与训练记录或权重不匹配")
        if baseline is None:
            baseline = ev["base"]
            report.update(config, base=summarize(baseline, dev))
        elif baseline != ev["base"] or any(report[k] != v for k, v in config.items()):
            raise ValueError("两组基线或训练预算不一致")
        report[mode] = dict(dev_after=loss, **summarize(ev["sft"], dev))
    return report


def run(source, dest, resume=False):
    train, dev = prepare(source, dest, resume)
    index = dest / "runs.json"
    runs = {}
    if resume and index.exists():
        for mode, raw in load(index).items():
            path = Path(raw)
            if mode not in MODES or path != RUNS / UUID(path.name).hex:
                raise ValueError("无效运行目录")
            runs[mode] = path
    for mode in MODES:
        if mode not in runs:
            folder = RUNS / uuid4().hex
            cmd = [
                sys.executable,
                "-m",
                "posttrain.cold",
                "--data",
                str(dest),
                "--epochs",
                str(EPOCHS),
                "--seed",
                str(SEED),
                "--run-id",
                folder.name,
            ]
            if mode == "staged":
                cmd.append("--staged")
            subprocess.run(cmd, check=True)
            runs[mode] = folder
            tmp = index.with_suffix(".tmp")
            tmp.write_text(json.dumps(runs, default=str), "utf8")
            tmp.replace(index)
        folder = runs[mode]
        validate_run(folder, mode, digest(dest / "manifest.json"), len(train), len(dev))
        audit = folder / "order_eval.json"
        if not audit.exists() or "sft" not in load(audit):
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "posttrain.cold_eval",
                    "--data",
                    str(dest),
                    "--run",
                    str(folder),
                    "--order-audit",
                ],
                check=True,
            )
    result = compare(dest, runs)
    (dest / "comparison.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", "utf8"
    )
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("--resume", type=Path, help="复核原样本，复用已完成的训练组与评测")
    args = p.parse_args()
    dest = args.resume or Path(".labmate/order63") / uuid4().hex
    print(dest, flush=True)
    print(run(args.source, dest, args.resume is not None))


if __name__ == "__main__":
    main()
