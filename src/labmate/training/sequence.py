"""按单次无参、携参、并行、恢复四个阶段生成后续训练用的独立决策。"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from uuid import uuid4

from .cold_data import examples
from .curriculum import check_bank, item
from .data import dump, sha
from .quality import inspect_record
from .runner import write


def phase(row):
    if row["resumed"]:
        return 4
    calls = row["messages"][-1]["tool_calls"]
    if len(calls) > 1:
        return 3
    return 2 if calls[0]["function"]["arguments"] else 1


def keep(row, known):
    ctx = sha(row["messages"][:2])
    target = sha([c["function"] for c in row["messages"][-1]["tool_calls"]])
    if ctx in known:
        if known[ctx] != target:
            raise ValueError("压缩后的同一上下文对应不同动作，需复核")
        return False
    known[ctx] = target
    return True


def export(root, quality, out):
    bank = check_bank()
    manifest = json.loads((quality / "manifest.json").read_text("utf8"))
    audit = quality / "audit.jsonl"
    if (
        manifest["dataset"] != bank["checksum"]
        or manifest["source"] != "rules"
        or manifest["near"]
        or hashlib.sha256(audit.read_bytes()).hexdigest() != manifest["files"]["audit"]
    ):
        raise ValueError("质检摘要不符")
    records = [json.loads(x) for x in audit.read_text("utf8").splitlines()]
    if sorted(x["task"] for x in records) != bank["ids"]:
        raise ValueError("审计记录不完整")
    known = {}
    report = dict(
        source="rules",
        dataset=bank["checksum"],
        audit=manifest["files"]["audit"],
        episodes={},
        hashes={},
        phases={},
    )
    out.mkdir(parents=True, exist_ok=False)
    for split in ("train", "dev"):
        selected = []
        for x in records:
            uid = x["task"]
            if x["split"] != item("oracle", uid)["split"]:
                raise ValueError("审计划分错误")
            if x["split"] != split or x["tier"] != "eligible":
                continue
            r = json.loads((root / uid / "episodes.jsonl").read_text("utf8"))
            if (
                x["source"] != "rules"
                or r["task_id"] != uid
                or r["hash"] != x["hash"]
                or inspect_record(r, bank["checksum"]) != "eligible"
            ):
                raise ValueError("非已回放的合格样本")
            report["episodes"][uid] = r["hash"]
            for row in examples(r, include_resumed=True):
                if keep(row, known):
                    selected.append(dict(row, phase=phase(row)))
        selected.sort(key=lambda row: (row["phase"], sha([611, row["task"], row["turn"]])))
        counts = Counter(row["phase"] for row in selected)
        if set(counts) != {1, 2, 3, 4}:
            raise ValueError("存在空的学习阶段")
        report["phases"][split] = dict(counts)
        report["hashes"][split] = sha(selected)
        write(out / (split + ".jsonl"), selected)
    (out / "manifest.json").write_text(dump(report), "utf8")
    return report["phases"]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("quality", type=Path)
    a = p.parse_args()
    dest = Path(".labmate/sequence") / uuid4().hex
    print(dest, flush=True)
    print(export(a.root, a.quality, dest))
