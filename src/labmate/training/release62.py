"""重放、内容复核、上下文去重、继承已审核基线。失败示例与教师标签分开保存。"""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from uuid import uuid4

from ..materials import is_link
from .bailian import MODELS
from .curriculum import check_bank, item
from .data import check, dump, sha
from .distill import VERSION, fingerprint, read, reason, segments
from .repair import verify
from .runner import replay, write

# 两版题库命名不相同。将人工复核发现的按键同主题映射到旧验证族。
RELATED = {"lab61-mcu-02": "mcu-button"}


def baseline(folder):
    m = json.loads((folder / "manifest.json").read_text("utf8"))
    if m["schema"] != VERSION or m["dataset"] != check()["checksum"]:
        raise ValueError("基线不匹配")
    result = {}
    for name in ("train", "validation", "audit"):
        path = folder / (name + ".jsonl")
        if (
            is_link(path)
            or hashlib.sha256(path.read_bytes()).hexdigest() != m["files"][name]["sha256"]
        ):
            raise ValueError("基线校验失败")
        result[name] = [json.loads(line) for line in path.read_text("utf8").splitlines()]
        if len(result[name]) != m["files"][name]["rows"]:
            raise ValueError("基线计数错误")
    admitted = {row["hash"] for row in result["audit"] if row["tier"] == "approved"}
    for split in ("train", "validation"):
        for row in result[split]:
            if (
                row["source"] != "teacher"
                or row["episode_hash"] not in admitted
                or (row["family"] in m["validation_families"]) != (split == "validation")
            ):
                raise ValueError("基线审核或分组错误")
    return result, m


def context_key(row):
    # 不因调用编号、时间或返回的动作不同而重复监督同一失败上下文。
    context = [
        {k: v for k, v in msg.items() if k not in ("tool_call_id", "tool_calls")}
        for msg in row["messages"][:-2]
    ]
    return sha([row["task"], row["kind"], context])


def label(row):
    return dict(
        schema=VERSION,
        source="teacher",
        id=row["hash"][:32],
        end_turn=sum(m["role"] == "assistant" for m in row["messages"]),
        episode_hash=row["hash"],
        task_id=row["task"],
        family=item("oracle", row["task"])["family"],
        model=row["model"],
        revision=row["model"],
        profile=row["profile"],
        messages=row["messages"],
        loss_mask=row["loss_mask"],
        tools=row["tools"],
        training_kind="repair",
    )


def build(root, old, reviews, out):
    bank = check_bank()
    prior, m = baseline(old)
    buckets = defaultdict(list, prior)
    validation = set(m["validation_families"])
    seen = set()
    reviewed = set()
    counts = defaultdict(Counter)
    candidates = []
    for r in read(sorted(root.glob("batch-*"))):
        replay(r)
        if r["dataset"] != bank["checksum"] or r["provider"] != "teacher" or r["split"] != "train":
            raise ValueError("完整轨迹来源不匹配")
        candidates.append(
            (
                r,
                "full",
                reason(r) == "candidate",
                r["task_id"],
                sum(t["total_tokens"] for t in r["usage"] if t),
            )
        )
    for f in sorted(root.glob("repair-*/*.json")):
        if is_link(f) or is_link(f.parent):
            raise ValueError("拒绝链接")
        r = json.loads(f.read_text("utf8"))
        candidates.append((r, "repair", verify(r), r["task"], r["usage"]["total_tokens"]))
    for r, kind, passed, uid, tokens in candidates:
        model = r["model"]
        stats = counts[model]
        stats[kind] += 1
        stats["tokens"] += tokens
        family = item("oracle", uid)["family"]
        if family in validation:
            raise ValueError("验证族泄漏")
        decision = reviews.get(r["hash"])
        if decision:
            reviewed.add(r["hash"])
        if not passed:
            tag = "hard"
        elif RELATED.get(family) in validation:
            tag = "related_to_prior_validation"
        elif not decision:
            tag = "candidate"
        elif decision != "accept":
            tag = "rejected"
        else:
            key = (kind, context_key(r) if kind == "repair" else fingerprint(r))
            tag = "duplicate" if key in seen else "approved"
            seen.add(key)
        stats[kind + "_" + tag] += 1
        if tag == "approved":
            samples = [label(r)] if kind == "repair" else list(segments(r))
            buckets["train"].extend(samples)
            stats["new_rows"] += len(samples)
        else:
            buckets["candidate" if tag == "candidate" else "hard"].append(r)
        buckets["audit"].append(
            dict(
                hash=r["hash"],
                task=uid,
                family=family,
                model=model,
                source="teacher",
                kind=kind,
                tier=tag,
                review=decision,
            )
        )
    if reviewed != set(reviews):
        raise ValueError("复核不属于本批次")
    if set(counts) - set(MODELS.values()):
        raise ValueError("未授权的教师")
    out.mkdir(parents=True, exist_ok=False)
    files = {}
    for name in ("train", "validation", "audit", "hard", "candidate", "offline"):
        path = out / (name + ".jsonl")
        write(path, buckets[name])
        files[name] = dict(
            rows=len(buckets[name]), sha256=hashlib.sha256(path.read_bytes()).hexdigest()
        )
    report = dict(
        schema=VERSION,
        dataset=bank["checksum"],
        prior_dataset=m["dataset"],
        prior_train=m["files"]["train"]["rows"],
        files=files,
        validation_families=sorted(validation),
        reviews=sha(reviews),
        teacher_stats=dict(counts),
        tokens=sum(c["tokens"] for c in counts.values()),
    )
    (out / "manifest.json").write_text(dump(report), "utf8")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--reviews", type=Path)
    a = p.parse_args()
    out = Path(".labmate/distill") / uuid4().hex
    print(out, flush=True)
    result = build(
        Path(".labmate/teachers62"),
        Path(".labmate/distill/v06-release"),
        json.loads(a.reviews.read_text("utf8")) if a.reviews else {},
        out,
    )
    print(result["teacher_stats"], result["tokens"])
