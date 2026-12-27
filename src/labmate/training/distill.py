"""只消费本机可信采集目录。重放与内容抽检分离，保留完整的去向索引。"""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from uuid import uuid4

from ..materials import is_link
from ..registry import arguments
from .bailian import MODELS
from .data import check, dump, load, sha
from .env import PROFILE
from .reward import DEFAULT
from .runner import replay, summary, write

VERSION = "labmate.sft.v1"
BLOCK = re.compile(
    r"(?i)sk-[\w.-]{10,}|bearer\s+\S+|<\|im_|<think>|reasoning_content|ISOLATION_CANARY"
)


def fingerprint(r):
    # 忽略服务端随机 call_id、同轮顺序之外的 JSON 表示差异。
    return sha(
        [
            r["task_id"],
            [
                [(c["name"], arguments(c["arguments"])) for c in step["action"]]
                for step in r["steps"]
            ],
        ]
    )


def segments(r):
    """用户更正触发系统重建。下一段必须从实际发送的 next_input 开始。"""
    messages = list(r["input"])
    base = len(messages)
    for i, step in enumerate(r["steps"]):
        messages.extend(step["messages"])
        if step["next_input"] is not None or i + 1 == len(r["steps"]):
            yield dict(
                schema=VERSION,
                source=r["provider"],
                id=r["episode_id"],
                end_turn=i + 1,
                episode_hash=r["hash"],
                task_id=r["task_id"],
                family=r["source_group"],
                model=r["model"],
                revision=r["revision"],
                profile=r.get("profile"),
                tools=r["tools"],
                messages=messages,
                loss_mask=[
                    int(j >= base and m["role"] == "assistant") for j, m in enumerate(messages)
                ],
            )
            messages = list(step["next_input"] or [])
            base = len(messages)


def reason(r):
    s = r["score"]
    if r["split"] != "train" or r["provider"] not in ("teacher", "mock", "rules"):
        return "excluded"
    if r["truncated"] or not r["terminated"] or not s["passed"]:
        return "hard"
    if (
        r["errors"]
        or s["errors"]
        or s["violations"]
        or s["reward"] < 0.9
        or s["weights"] != DEFAULT
        or s["evidence_valid"] != 1
        or s["argument_accuracy"] != 1
        or s["required_files"] != 1
        or s["numeric"] is False
        or r["fallback"]
    ):
        return "hard"
    if BLOCK.search(dump(list(segments(r)))):
        return "quarantine"
    if r["provider"] != "teacher":
        return "offline"
    if (
        r.get("profile") not in (PROFILE, "actions-v5.3", "actions-v5.2", "actions-v5.1")
        or r["model"] not in MODELS.values()
        or r["revision"] != r["model"]
        or len(r["usage"]) != r["step_count"]
        or not all(
            u and type(u.get("total_tokens")) is int and u["total_tokens"] > 0 for u in r["usage"]
        )
    ):
        return "quarantine"
    return "candidate"


def partition(families, prior_audit=None, prior_validation=(), courses=None):
    """只在新族中补充验证样本，旧版已划分的训练族与验证族保持不变。"""
    families = sorted(set(families), key=lambda x: sha([501, x]))
    old = {x["family"] for x in prior_audit or [] if x["tier"] == "approved"}
    held = set(prior_validation)
    if not held <= old or not old <= set(families):
        raise ValueError("旧有划分缺失或不一致")
    n = max(1, len(families) // 5) if len(families) > 1 else 0
    extra = [f for f in families if f not in old]
    # 与旧版合并时优先覆盖尚未进入验证集的课程。哈希顺序打破平局。
    if courses:
        while len(held) < n and extra:
            counts = Counter(courses[f] for f in held)
            pick = min(extra, key=lambda f: counts[courses[f]])
            held.add(pick)
            extra.remove(pick)
    return held | set(extra[: max(0, n - len(held))])


def build(records, folder, reviews=None, baseline=None):
    """审核绑定不可变轨迹 hash。没有肯定审核的样本只作候选。"""
    manifest = check()
    reviews = {} if reviews is None else reviews
    records = list(records)
    if not records:
        raise ValueError("空输入")
    if set(reviews) - {r["hash"] for r in records} or any(
        v not in ("accept", "reject") for v in reviews.values()
    ):
        raise ValueError("审核文件与输入不匹配")
    buckets = defaultdict(list)
    audit = []
    seen = set()
    by_provider = defaultdict(list)
    by_model = defaultdict(list)
    # 先选择已复核样本，其次按分数、工具轮数与哈希打破平局。
    for r in records:
        replay(r)
    records.sort(
        key=lambda r: (
            reviews.get(r["hash"]) != "accept",
            -r["score"]["reward"],
            r["step_count"],
            r["hash"],
        )
    )
    for r in records:
        by_provider[r["provider"]].append(r)
        by_model[r["model"]].append(r)
        tag = reason(r)
        key = None
        if tag in ("candidate", "offline"):
            key = fingerprint(r)
            identity = (tag, key)
            if tag == "candidate" and reviews.get(r["hash"]) == "reject":
                tag = "rejected"
            elif identity in seen:
                tag = "duplicate"
            else:
                seen.add(identity)
                if tag == "candidate" and reviews.get(r["hash"]) == "accept":
                    tag = "approved"
                buckets[tag].extend(segments(r))
        if tag in ("hard", "rejected"):
            buckets["hard"].append(r)
        audit.append(
            dict(
                hash=r["hash"],
                task=r["task_id"],
                source=r["provider"],
                model=r["model"],
                profile=r.get("profile"),
                family=r["source_group"],
                tier=tag,
                reason=r["reason"],
                reward=r["score"]["reward"],
                errors=r["errors"],
                violations=r["score"]["violations"],
                fingerprint=key,
            )
        )
    old = []
    held = []
    if baseline:
        from .expand import prior

        old = prior(baseline)
        held = json.loads((baseline / "manifest.json").read_text("utf8"))["validation_families"]
        retained = {x["hash"] for x in audit if x["tier"] == "approved"}
        if any(x["tier"] == "approved" and x["hash"] not in retained for x in old):
            raise ValueError("缺少已复核基线样本")
    visible = load("visible")
    courses = {x["family"]: visible[x["task_id"]]["course"] for x in buckets["approved"]}
    validation = partition(courses, old, held, courses if baseline else None)
    for x in buckets.pop("approved", []):
        buckets["validation" if x["family"] in validation else "train"].append(x)
    buckets["audit"] = audit
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    files = {}
    for name in ("train", "validation", "candidate", "offline", "hard", "audit"):
        p = folder / (name + ".jsonl")
        write(p, buckets[name])
        files[name] = dict(
            rows=len(buckets[name]), sha256=hashlib.sha256(p.read_bytes()).hexdigest()
        )
    report = dict(
        schema=VERSION,
        dataset=manifest["checksum"],
        files=files,
        tiers=dict(Counter(a["tier"] for a in audit)),
        validation_families=sorted(validation),
        reviews=sha(reviews),
        model_metrics={
            m: dict(
                **summary(rs),
                calls=sum(len(r.get("usage", [])) for r in rs),
                profiles=dict(Counter(str(r.get("profile")) for r in rs)),
                approved=sum(x["tier"] == "approved" and x["model"] == m for x in audit),
                tokens=sum(
                    u["total_tokens"]
                    for r in rs
                    for u in r.get("usage", [])
                    if u and "total_tokens" in u
                ),
            )
            for m, rs in by_model.items()
        },
        split_families={
            split: sorted({r["family"] for r in buckets[split]})
            for split in ("train", "validation")
        },
        metrics={p: summary(rs) for p, rs in by_provider.items()},
        total_tokens=sum(
            u["total_tokens"]
            for r in records
            for u in r.get("usage", [])
            if u and "total_tokens" in u
        ),
        tasks=len({r["task_id"] for r in records}),
        courses=dict(Counter(load("visible")[r["task_id"]]["course"] for r in records)),
    )
    (folder / "manifest.json").write_text(dump(report) + "\n", "utf8")
    return report


def read(paths):
    for root in paths:
        if is_link(root):
            raise ValueError("拒绝链接")
        for f in sorted(root.glob("*/episodes.jsonl")) if root.is_dir() else [root]:
            if is_link(f.parent) or is_link(f):
                raise ValueError("拒绝链接")
            for line in f.read_text("utf8").splitlines():
                yield json.loads(line)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("inputs", type=Path, nargs="+")
    p.add_argument("--reviews", type=Path)
    p.add_argument("--baseline", type=Path)
    a = p.parse_args()
    folder = Path(".labmate/distill") / uuid4().hex
    reviews = json.loads(a.reviews.read_text("utf8")) if a.reviews else {}
    report = build(read(a.inputs), folder, reviews, a.baseline)
    print(folder, dump(report))


if __name__ == "__main__":
    main()
