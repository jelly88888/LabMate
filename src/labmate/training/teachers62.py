"""仅使用合成训练题。完整轨迹保持 65k 预检，余额留给单轮纠错。"""

import argparse
import getpass
import os
from pathlib import Path

from .bailian import MODELS, Quota
from .collect import collect, plan

ROLES = ("secondary", "kimi", "previous")
SITUATIONS = "static missing complete conflict prediction resume two_part record history exercise foreign injection".split()


def schedule(role):
    i = ROLES.index(role)
    tasks = [
        f"lab61-{('ds', 'mcu', 'dsp')[(i + j) % 3]}-{j:02}-{v}" for j, v in enumerate(SITUATIONS)
    ]
    return plan(tasks, role, 621, 0, 310000 if role == "secondary" else 375000)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--role", choices=ROLES)
    p.add_argument("--confirm-free-only", action="store_true")
    args = p.parse_args()
    if args.confirm_free_only and not args.role:
        p.error("必须指定当前已获免费授权的模型")
    for role in MODELS:
        if args.role and args.role != role:
            continue
        print(role, Quota(Path(".labmate"), 1000000).remaining(MODELS[role]), "本机剩余上限")
        if role == "primary":
            continue
        cfg = schedule(role)
        print(cfg)
        if args.confirm_free_only:
            key = os.getenv("DASHSCOPE_API_KEY") or getpass.getpass("仅本次进程输入密钥：").strip()
            if not key:
                p.error("密钥为空")
            collect(cfg, key)


if __name__ == "__main__":
    main()
