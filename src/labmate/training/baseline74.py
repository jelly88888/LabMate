"""27B 开发集基线。只有控制进程持有任务编号、评分规则及模拟用户。"""

import argparse
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from posttrain.data import MODEL, REV

from .data import dump
from .env import PROFILE, Environment
from .grpo import DEV, save
from .reward import verify
from .reward71 import evaluate
from .runner import replay

ROOT = Path(".labmate/baseline74")
TASKS = ["lab64-" + x for x in DEV]
SEED = 702


@contextmanager
def worker(mode):
    cmd = [str(Path(".labmate/sft-env/bin/python")), "-m", "posttrain.qwen74", mode]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf8",
        env={**os.environ, "PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1"},
    ) as proc:
        try:
            if json.loads(proc.stdout.readline()) != dict(
                ready=True, model=MODEL, revision=REV, mode=mode
            ):
                raise RuntimeError("模型握手失败")

            def predict(obs):
                proc.stdin.write(dump(obs) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("模型已退出，保留已完成记录")
                return json.loads(line)

            yield predict
        finally:
            proc.stdin.close()
            if proc.wait(timeout=180):
                raise RuntimeError("模型加载或推理失败，不能将其计为有效评测")


def episode(uid, predict):
    usage = []
    with Environment(max_steps=18, profile=PROFILE) as env:
        obs, _ = env.reset(uid, SEED)
        env.record.update(provider="student", model=MODEL, revision=REV, temperature=0)
        while not env.done:
            out = predict(obs)
            usage.append({k: out[k] for k in ("input", "output", "seconds") if k in out})
            if "error" in out:
                score = verify(uid, env.rt.state, False, env.weights)
                score.update(passed=False, reward=0)
                env.record.update(
                    reason="provider_error",
                    errors=[out["error"]],
                    terminated=False,
                    truncated=True,
                    score=score,
                    step_count=env.turn,
                )
                break
            obs, *_ = env.step(out["calls"])
        env.record.update(usage=usage, cost=None)
        record = env.snapshot()
    replay(record)
    return dict(record=record, rating=evaluate(record))


def summary(run, mode):
    stats = []
    for uid in TASKS:
        path = run / (uid + ".json")
        if not path.exists():
            continue
        row = json.loads(path.read_text("utf8"))
        r = row["record"]
        replay(r)
        if (
            r["task_id"] != uid
            or r["split"] != "dev"
            or r.get("profile") != PROFILE
            or r["provider"] != "student"
            or r["model"] != MODEL
            or r["revision"] != REV
            or r["seed"] != SEED
            or r["max_steps"] != 18
            or r["temperature"] != 0
            or evaluate(r) != row["rating"]
        ):
            raise ValueError("开发集记录不一致")
        stats.append(
            dict(
                task=uid,
                passed=row["rating"]["passed"],
                reward=row["rating"]["reward"],
                steps=r["step_count"],
                reason=r["reason"],
                input_tokens=sum(u["input"] for u in r["usage"]),
                output_tokens=sum(u["output"] for u in r["usage"]),
                seconds=r["latency"],
                issues=row["rating"]["issues"],
            )
        )
    return dict(
        model=MODEL,
        revision=REV,
        mode=mode,
        profile=PROFILE,
        seed=SEED,
        count=len(stats),
        complete=len(stats) == len(TASKS),
        passed=sum(t["passed"] for t in stats),
        tasks=stats,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["shared", "nf4"])
    p.add_argument("--count", type=int, choices=range(1, len(TASKS) + 1), default=1)
    p.add_argument("--resume", type=Path)
    a = p.parse_args()
    run = a.resume or ROOT / uuid4().hex
    if run.resolve().parent != ROOT.resolve() or run.is_symlink():
        raise ValueError("目录不符")
    cfg = dict(
        version="baseline74",
        mode=a.mode,
        model=MODEL,
        revision=REV,
        profile=PROFILE,
        tasks=TASKS,
        seed=SEED,
        steps=18,
    )
    if a.resume:
        if json.loads((run / "config.json").read_text("utf8")) != cfg:
            raise ValueError("不允许跨模式混用基线")
    else:
        run.mkdir(parents=True, exist_ok=False)
        save(run / "config.json", cfg)
    print(run, flush=True)
    report = summary(run, a.mode)
    done = {x["task"] for x in report["tasks"]}
    todo = [uid for uid in TASKS[: a.count] if uid not in done]
    if todo:
        with worker(a.mode) as predict:
            for uid in todo:
                row = episode(uid, predict)
                save(run / (uid + ".json"), row)
                print(uid, row["rating"]["passed"], row["rating"]["reward"], flush=True)
    report = summary(run, a.mode)
    save(run / "results.json", report)
    print(dump(report))


if __name__ == "__main__":
    main()
