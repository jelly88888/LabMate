"""冻结新盲测族，分开保存规则示范、开发集和拒绝原因。"""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
from uuid import uuid4

from . import courses64, curriculum
from .data import case, dump, sha
from .distill import segments
from .quality import canonical, inspect_record
from .runner import replay, rollout, write


def audit():
    seen = {}
    codes = []
    tasks = set()
    for bank in (curriculum, courses64):
        for uid in bank.check_bank()["ids"]:
            spec = case("oracle", uid)
            row = case("visible", uid)
            if seen.setdefault(spec["family"], spec["split"]) != spec["split"] or sha(row) in tasks:
                raise ValueError("跨集合或重复任务")
            tasks.add(sha(row))
            if spec["category"] != "complete":
                continue
            code = canonical(next(v for k, v in row["materials"].items() if k.startswith("main.")))
            for split, old in codes:
                if (
                    spec["split"] != split
                    and SequenceMatcher(None, code, old, autojunk=False).ratio() >= 0.82
                ):
                    raise ValueError("跨集代码近重复 " + uid)
            codes.append((spec["split"], code))
    return dict(families=dict(Counter(seen.values())), tasks=len(tasks))


def release(out, previous=None):
    report = audit()
    out.mkdir(parents=True, exist_ok=False)
    counts = Counter()
    rows = Counter()
    ids = [
        uid
        for bank in ((curriculum, courses64) if previous else (courses64,))
        for uid in bank.check_bank()["ids"]
        if case("oracle", uid)["split"] != "test"
    ]

    def one(uid):
        if uid.startswith("lab61-"):
            record = json.loads((previous / uid / "episodes.jsonl").read_text("utf8"))
        else:
            record = rollout(uid, seed=641)
        if record["task_id"] != uid:
            raise ValueError("任务标识不匹配")
        replay(record)
        tier = inspect_record(record, case("manifest", uid)["checksum"])
        write(out / uid / "episodes.jsonl", [record])
        return record, tier

    with (
        ThreadPoolExecutor(max_workers=3) as pool,
        (out / "train.jsonl").open("x", encoding="utf8") as train,
        (out / "dev.jsonl").open("x", encoding="utf8") as dev,
        (out / "audit.jsonl").open("x", encoding="utf8") as log,
    ):
        for i, (r, tier) in enumerate(pool.map(one, ids), 1):
            split = r["split"]
            counts[split + "_" + tier] += 1
            log.write(dump(dict(task=r["task_id"], tier=tier, hash=r["hash"], split=split)) + "\n")
            if tier == "eligible":
                for row in segments(r):
                    (train if split == "train" else dev).write(dump(row) + "\n")
                    rows[split] += 1
            if i % 120 == 0:
                print(i, counts, flush=True)
    import hashlib

    report.update(
        source="rules",
        previous=previous is not None,
        counts=dict(counts),
        rows=dict(rows),
        files={},
    )
    for name in ("audit", "train", "dev"):
        with (out / (name + ".jsonl")).open("rb") as f:
            report["files"][name] = hashlib.file_digest(f, "sha256").hexdigest()
    (out / "manifest.json").write_text(dump(report), "utf8")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--previous", type=Path)
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    out = Path(".labmate/release64") / uuid4().hex
    if args.check:
        print(audit())
    else:
        print(out, flush=True)
        print(release(out, args.previous))
