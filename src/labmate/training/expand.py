"""三教师覆盖优先的采集计划。预览和在线执行共用同一份计划。"""

import argparse
import getpass
import json
import os
from collections import Counter
from pathlib import Path

from .collect import collect, plan
from .data import check, dump, load, sha

ROLES = ("secondary", "kimi", "previous")
PILOT = Path(".labmate/distill/pilot")
SEED = 601


def prior(folder):
    from hashlib import sha256

    report = json.loads((folder / "manifest.json").read_text("utf8"))
    data = (folder / "audit.jsonl").read_bytes()
    if (
        report["dataset"] != check()["checksum"]
        or sha256(data).hexdigest() != report["files"]["audit"]["sha256"]
    ):
        raise ValueError("基线数据不匹配")
    return [json.loads(x) for x in data.decode().splitlines()]


def schedule(audit, seed=SEED):
    oracle = load("oracle")
    courses = {k: x["course"] for k, x in load("visible").items()}
    accepted = {x["task"] for x in audit if x["tier"] == "approved"}
    attempted = {x["task"] for x in audit}
    queues = {k: [] for k in ROLES}
    # 优先覆盖尚未有示范的题目，每门课均匀分配到三个模型。
    for course in ("dsp", "mcu", "ds"):
        todo = [
            k
            for k, v in oracle.items()
            if v["split"] == "train" and courses[k] == course and k not in accepted
        ]
        todo.sort(key=lambda k: (k in attempted, sha([seed, k])))
        for uid in todo:
            role = min(
                ROLES,
                key=lambda r: (
                    len(queues[r]),
                    sum(courses[x] == course for x in queues[r]),
                    sha([seed, uid, r]),
                ),
            )
            queues[role].append(uid)
    for role, q in queues.items():
        # 交替课程，避免预算不足时漏掉整门课程。
        groups = {c: [k for k in q if courses[k] == c] for c in ("dsp", "mcu", "ds")}
        queues[role] = [g[i] for i in range(len(q)) for g in groups.values() if i < len(g)]
    if {k for tasks in queues.values() for k in tasks} != {
        k for k, v in oracle.items() if v["split"] == "train"
    } - accepted:
        raise ValueError("存在未分配的课程任务")
    return queues


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--pilot", type=Path, default=PILOT)
    p.add_argument("--role", choices=ROLES)
    p.add_argument("--tokens", type=int, default=800000)
    p.add_argument("--confirm-free-only", action="store_true")
    a = p.parse_args()
    if a.confirm_free_only and not a.role:
        p.error("仅可对当前已确认用完即停的单个辅助模型启动")
    if not 65000 <= a.tokens <= 900000:
        p.error("每个辅助模型计划仅允许 65000 至 900000 Token")
    visible = load("visible")
    for role, tasks in schedule(prior(a.pilot)).items():
        if not tasks or (a.role and role != a.role):
            continue
        cfg = plan(tasks, role, SEED, 0, a.tokens)
        print(role, dump(cfg), dict(Counter(visible[k]["course"] for k in tasks)), flush=True)
        if a.confirm_free_only:
            key = (
                os.getenv("DASHSCOPE_API_KEY")
                or getpass.getpass("百炼 API Key（仅本进程使用）: ").strip()
            )
            if not key:
                p.error("缺少密钥")
            collect(cfg, key)


if __name__ == "__main__":
    main()
