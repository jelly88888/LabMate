"""用 python -m labmate.training 运行可复现实验。"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from .data import DATA, check, generate, load
from .env import contracts
from .runner import export, group, replay, rollout, summary, write


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices="check list generate run batch group replay export".split())
    p.add_argument("--task", default="dsp-fft-normal")
    p.add_argument("--split", default="all", choices=["all", "train", "dev", "test"])
    p.add_argument("--provider", choices=["rules", "mock", "teacher", "student"], default="rules")
    p.add_argument("--seed", type=int, default=401)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=3)
    p.add_argument("--steps", type=int, default=24)
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--temperature", type=float, default=0)
    p.add_argument("--input", type=Path)
    p.add_argument("--revision")
    p.add_argument("--confirm-synthetic-live", action="store_true")
    args = p.parse_args()
    if args.cmd == "generate":
        for k, v in generate().items():
            (DATA / (k + ".json")).write_text(
                json.dumps(v, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
            )
    manifest = check()
    ids = [
        i
        for i in manifest["ids"]
        if args.split == "all" or load("oracle")[i]["split"] == args.split
    ]
    if args.cmd in ("check", "generate", "list"):
        print(manifest["counts"], manifest["checksum"], len(contracts()), "tools")
        if args.cmd == "list":
            print(*ids, sep="\n")
        return
    dest = Path(".labmate/training") / uuid4().hex
    if args.cmd in ("replay", "export"):
        if not args.input:
            p.error("需要 --input")
        records = [json.loads(line) for line in args.input.read_text("utf8").splitlines()]
        if args.cmd == "replay":
            print("一致", sum(replay(r) for r in records))
        else:
            print(dest, export(records, dest))
        return
    opts = dict(provider=args.provider, max_steps=args.steps, temperature=args.temperature)
    if args.provider in ("teacher", "student"):
        from ..config import Settings

        if args.cmd == "batch":
            p.error("真实调用只开放单题和单组预算")
        opts.update(
            settings=Settings.load(), confirmed=args.confirm_synthetic_live, revision=args.revision
        )
    if args.cmd == "batch":
        if args.limit < 1:
            p.error("数量必须为正")
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            records = list(pool.map(lambda uid: rollout(uid, args.seed, **opts), ids[: args.limit]))
    elif args.cmd == "group":
        records, adv = group(args.task, seed=args.seed, workers=args.workers, **opts)
        print("组内优势", adv)
    else:
        records = [rollout(args.task, args.seed, **opts)]
        print(records[0]["score"])
    dest = dest / "episodes.jsonl"
    write(dest, records)
    print(dest, summary(records))


if __name__ == "__main__":
    main()
