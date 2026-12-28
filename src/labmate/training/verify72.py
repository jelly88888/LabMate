"""离线审计训练记录，重新执行工具并按可见历史核验所选动作。"""

import argparse
import json
import math
from pathlib import Path

from posttrain.data import digest
from posttrain.grpo import advantages

from .data import dump, sha
from .grounded import request
from .grpo import backend, checkpoint_hash, episode, metrics, plan, save
from .reward71 import evaluate
from .runner import replay


def read(p):
    return json.loads(p.read_text("utf8"))


def check_row(row, uid):
    r = row["record"]
    if r["task_id"] != uid or not replay(r):
        raise ValueError("轨迹不符")
    rating = evaluate(r)
    if (
        rating != row["rating"]
        or rating["passed"] != row["passed"]
        or rating["reward"] != row["reward"]
    ):
        raise ValueError("奖励不符")
    count = 0
    for i, (step, event) in enumerate(zip(r["steps"], row["policy"], strict=True)):
        visible = request(dict(input=r["input"], steps=r["steps"][:i]))
        actual = [
            dict(name=a["name"], arguments=json.loads(a["arguments"])) for a in step["action"]
        ]
        idx = event["choice"]
        if (
            sha(visible) != event["prompt"]
            or not 0 <= idx < len(visible["options"])
            or visible["options"][idx] != actual
            or not event["branches"]
        ):
            raise ValueError("决策与工具调用不一致")
        prev = -1
        for b in event["branches"]:
            if (
                len(set(b["allowed"])) < 2
                or b["token"] not in b["allowed"]
                or not prev < b["position"] < 1024
                or not all(math.isfinite(b[k]) and b[k] <= 0 for k in ("old", "reference"))
            ):
                raise ValueError("决策位置或概率无效")
            prev = b["position"]
            count += 1
    return count


def audit(root, sft=None):
    state = read(root / "progress.json")
    cfg = state["config"]
    expected = plan(len(cfg["tasks"]), cfg["k"], cfg["seed"], cfg["temperature"], cfg["lr"])
    if any(cfg[k] != v for k, v in expected.items()):
        raise ValueError("训练清单错误")
    train = []
    groups = []
    for i, (g, uid) in enumerate(zip(state["groups"], cfg["tasks"], strict=True), 1):
        folder = root / f"group-{i}"
        file = folder / "samples.json"
        if (
            g["index"] != i
            or g["task"] != uid
            or checkpoint_hash(folder) != g["hashes"]
            or digest(folder / "adapter_config.json") != cfg["adapter_config"]
            or digest(file) != g["records"]
        ):
            raise ValueError("轨迹或检查点错误")
        rows = read(file)
        n = sum(check_row(r, uid) for r in rows)
        rewards = [x["reward"] for x in rows]
        adv = advantages(rewards)
        if (
            len(rows) != cfg["k"]
            or n != g["tokens"]
            or adv != g["advantages"]
            or rewards != g["rewards"]
            or any(g[k] != v for k, v in metrics(rows).items())
            or g["updates"] != (cfg["epochs"] if any(adv) else 0)
            or (g["delta"] > 0) != any(adv)
        ):
            raise ValueError("组内统计错误")
        train.extend(rows)
        groups.append(
            {
                k: g[k]
                for k in (
                    "index",
                    "task",
                    "mean",
                    "passed",
                    "updates",
                    "delta",
                    "loss",
                    "kl",
                    "tokens",
                )
            }
        )
    if len({r["record"]["episode_id"] for r in train}) != len(train):
        raise ValueError("重复轨迹编号")
    for stage in ("before", "after"):
        rows = read(root / (stage + ".json"))
        for uid, row in zip(cfg["dev"], rows, strict=True):
            check_row(row, uid)
        if metrics(rows) != state[stage]:
            raise ValueError("开发成绩错误")
    if sft:
        if digest(sft / "adapter/adapter_model.safetensors") != cfg["adapter"]:
            raise ValueError("参考适配器错误")
        with backend(sft, root, cfg) as send:
            if send("restore", group=len(groups)) != state["groups"][-1]["hashes"]:
                raise ValueError("最终复载失败")
            for uid, row in zip(cfg["dev"], rows, strict=True):
                fresh = episode(send, uid, cfg["seed"], True)
                if fresh["policy"] != row["policy"] or fresh["rating"] != row["rating"]:
                    raise ValueError("复载评测不一致")
    return dict(
        config=cfg,
        groups=groups,
        train=metrics(train),
        before=state["before"],
        after=state["after"],
        verified=len(train) + 2 * len(cfg["dev"]),
        reloaded=bool(sft),
        updates=sum(g["updates"] for g in groups),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--reload", type=Path)
    a = p.parse_args()
    report = audit(a.root, a.reload)
    save(a.root / "verified.json", report)
    print(dump({k: v for k, v in report.items() if k not in ("config", "groups")}))
