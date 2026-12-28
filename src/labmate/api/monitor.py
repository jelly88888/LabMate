"""只暴露本机 GRPO 的固定摘要字段，不转发自由文本、文件路径、调用参数或模型权重。"""

import hashlib
import json
import math
import re

from ..materials import is_link
from ..training.data import sha
from ..training.env import NAMES
from .store import ordinary


def number(x):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError
    return x


def totals(item):
    if item is None:
        return None
    return {k: number(item[k]) for k in ("passed", "count", "mean")}


def details(folder, group):
    path = folder / f"group-{group['index']}"
    if is_link(path):
        raise ValueError
    log = ordinary(path / "samples.json")
    if log.stat().st_size > 16_000_000:
        raise ValueError
    data = log.read_bytes()
    if hashlib.sha256(data).hexdigest() != group["records"]:
        raise ValueError
    rows = []
    for sample, adv, reward in zip(
        json.loads(data), group["advantages"], group["rewards"], strict=True
    ):
        r = sample["record"]
        if r.pop("hash") != sha(r) or sample["reward"] != reward or r["task_id"] != group["task"]:
            raise ValueError
        names = []
        for turn in r["steps"]:
            actions = [x["name"] for x in turn["action"]]
            if not set(actions) <= set(NAMES):
                raise ValueError
            names.append(actions)
        reason = r["reason"]
        rows.append(
            dict(
                passed=sample["passed"] is True,
                reward=number(reward),
                advantage=number(adv),
                reason=reason
                if reason in {"completed", "failed", "step_limit", "waiting_for_user", "timeout"}
                else "other",
                turns=names,
            )
        )
    return rows


def summary(folder):
    path = ordinary(folder / "progress.json")
    if path.stat().st_size > 200_000:
        raise ValueError
    state = json.loads(path.read_text("utf8"))
    cfg = state["config"]
    if cfg["version"] != "grpo70" or cfg["reward"] not in ("r1", "r2"):
        raise ValueError
    groups = []
    for index, g in enumerate(state["groups"], 1):
        if (
            index > 12
            or number(g["index"]) != index
            or not re.fullmatch(r"lab64-(dsp|mcu|ds)-\d\d-[a-z_]{1,16}", g["task"])
        ):
            raise ValueError
        metrics = {
            k: number(g[k])
            for k in ("index", "mean", "loss", "kl", "updates", "delta", "passed", "tokens")
        }
        groups.append(dict(**metrics, task=g["task"], samples=details(folder, g)))
    return dict(
        id=folder.name,
        version=cfg["reward"],
        total=len(cfg["tasks"]),
        k=number(cfg["k"]),
        lr=number(cfg["lr"]),
        groups=groups,
        before=totals(state.get("before")),
        after=totals(state.get("after")),
    )


def recent(root):
    if not root.is_dir() or is_link(root):
        return []
    folders = [
        p
        for p in root.iterdir()
        if re.fullmatch("[a-f0-9]{32}", p.name) and not is_link(p) and p.is_dir()
    ]
    rows = []
    for folder in sorted(folders, key=lambda x: x.stat().st_mtime, reverse=True)[:10]:
        try:
            rows.append(summary(folder))
        except (
            OSError,
            TypeError,
            KeyError,
            ValueError,
            AttributeError,
            OverflowError,
            RecursionError,
        ):
            continue
    return rows
