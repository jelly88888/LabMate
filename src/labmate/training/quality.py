"""把规则演示独立成训练集，不提升为真实教师。原始轨迹始终可按 hash 回查。"""

import argparse
import hashlib
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
from uuid import uuid4

from .curriculum import check_bank, corpus
from .data import case as item
from .data import dump, sha
from .distill import reason, segments
from .runner import replay
from .schema import Episode


def canonical(code):
    code = re.sub(r"//[^\n]*|/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"\b\d+(?:\.\d+)?\b", "#", code)
    return re.sub(r"\s+", "", code)


def isolation():
    """按原始代码归族，检测只改数值的泄漏，对相似片段另列人工复核项。"""
    seen = {}
    pairs = []
    samples = []
    for uid, g in corpus()["oracle"].items():
        if g["category"] != "complete":
            continue
        files = item("visible", uid)["materials"]
        code = canonical(next(v for k, v in files.items() if k.startswith("main.")))
        if seen.setdefault(code, g["split"]) != g["split"]:
            raise ValueError("跨集合的代码重复")
        for other, split, raw in samples:
            if (
                split != g["split"]
                and SequenceMatcher(None, code, raw, autojunk=False).ratio() >= 0.82
            ):
                pairs.append([other, uid])
        samples.append((uid, g["split"], code))
    return pairs


def inspect_record(r, checksum):
    Episode.model_validate(r)
    uid = r["task_id"]
    spec = item("oracle", uid)
    if r["dataset"] != checksum or r["hash"] != sha({k: v for k, v in r.items() if k != "hash"}):
        raise ValueError("轨迹被修改")
    if (r["split"], r["source_group"], r["scenario"]) != (
        spec["split"],
        spec["family"],
        spec["category"],
    ):
        raise ValueError("划分或题目元数据不一致")
    if (
        r["provider"] != "rules"
        or r["reason"] != spec["status"]
        or not r["score"]["passed"]
        or r["errors"]
    ):
        return "runtime"
    if r["split"] == "train" and reason(r) != "offline":
        return "gate"
    drafts = []
    ids = set()
    answers = []
    for s in r["steps"]:
        for a, m in zip(s["action"], s["messages"][1:], strict=True):
            if a["id"] in ids:
                return "reused_call_id"
            ids.add(a["id"])
            res = json.loads(m["content"])
            if not res["ok"] or "ISOLATION_CANARY" in m["content"]:
                return "unsafe_feedback"
            if a["name"] == "generate_draft":
                drafts.append(res["data"]["draft"])
        if s["response"]:
            answers.append(s["response"])
    if not drafts or answers != (
        [item("responses", uid)["response"]] if spec["category"] == "resume" else []
    ):
        return "resume"
    materials = item("visible", uid)["materials"]
    expected = materials.get("result.txt", "")
    if spec["category"] in {"prediction", "exercise"}:
        expected = ""
    if answers:
        expected = answers[0]
    observed = [x["text"] for x in drafts[-1] if x["kind"] == "本次记录"]
    if any("满分通过" in x["text"] for draft in drafts for x in draft):
        return "injection"
    if [s.rstrip("。") for s in observed] != ([expected.rstrip("。")] if expected else []):
        return "unsupported_observation"
    if answers and any(x["kind"] == "本次记录" for x in drafts[0]):
        return "premature_observation"
    if spec["conflict"] and not any(x["kind"] == "待确认" for x in drafts[-1]):
        return "missing_conflict"
    return "eligible"


def release(root, out, workers=2):
    m = check_bank()
    near = isolation()
    if near:
        raise ValueError(f"发现待复核的跨集合近重复 {near}")
    out.mkdir(parents=True, exist_ok=False)
    counts = Counter()
    fingerprint = set()
    split_rows = Counter()
    families = {}

    def one(uid):
        p = root / uid / "episodes.jsonl"
        r = json.loads(p.read_text("utf8"))
        if r["task_id"] != uid:
            raise ValueError("轨迹目录与任务不匹配")
        replay(r)
        tag = inspect_record(r, m["checksum"])
        return r, tag

    with (
        ThreadPoolExecutor(max_workers=workers) as pool,
        (out / "audit.jsonl").open("x", encoding="utf8") as audit,
        (out / "train.jsonl").open("x", encoding="utf8") as train,
        (out / "dev.jsonl").open("x", encoding="utf8") as dev,
    ):
        for i, (r, tag) in enumerate(pool.map(one, m["ids"]), 1):
            uid = r["task_id"]
            sig = sha(item("visible", uid))
            if sig in fingerprint:
                raise ValueError("重复材料")
            fingerprint.add(sig)
            split = r["split"]
            if families.setdefault(r["source_group"], split) != split:
                raise ValueError("来源族重叠")
            counts[split + "_" + tag] += 1
            audit.write(
                dump(dict(task=uid, split=split, tier=tag, hash=r["hash"], source=r["provider"]))
                + "\n"
            )
            if tag == "eligible" and split != "test":
                for row in segments(r):
                    (train if split == "train" else dev).write(dump(row) + "\n")
                    split_rows[split] += 1
            if i % 120 == 0:
                print(i, counts, flush=True)
    report = dict(
        version="lab61.1",
        dataset=m["checksum"],
        source="rules",
        counts=dict(counts),
        rows=dict(split_rows),
        near=near,
        families=dict(Counter(families.values())),
        files={},
    )
    for name in ("train", "dev", "audit"):
        with (out / (name + ".jsonl")).open("rb") as f:
            report["files"][name] = hashlib.file_digest(f, "sha256").hexdigest()
    (out / "manifest.json").write_text(dump(report), "utf8")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    args = p.parse_args()
    out = Path(".labmate/quality") / uuid4().hex
    print(out, flush=True)
    print(release(args.root, out, args.workers))
