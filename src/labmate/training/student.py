"""在开发集真实操作工具。隔离训练依赖，子进程只接收可见提示，不提供答案或分数。"""

import argparse
import json
import os
import subprocess
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from .cold_data import prompt
from .curriculum import check_bank, item
from .data import dump
from .env import Environment
from .runner import replay, write

DEV = (
    "ds-14-complete",
    "ds-15-missing",
    "dsp-14-static",
    "dsp-15-conflict",
    "mcu-14-prediction",
    "mcu-15-resume",
)


def play(predict, out, model, revision):
    check_bank()
    with ExitStack() as stack:
        tasks = []
        for key in DEV:
            uid = "lab61-" + key
            if item("oracle", uid)["split"] != "dev":
                raise ValueError("仅允许开发集")
            env = stack.enter_context(Environment(max_steps=16))
            env.reset(uid, seed=611)
            env.record.update(provider="student", model=model, revision=revision)
            tasks.append(env)
        while active := [e for e in tasks if not e.done]:
            batch = predict([prompt(e.record) for e in active])
            for e, actions in zip(active, batch, strict=True):
                # 空结果照常交给环境记为无效调用，不修补参数或提供备选动作。
                e.step(actions)
            print("turn", tasks[-1].turn, "active", len(active), flush=True)
        rows = [e.snapshot() for e in tasks]
    for r in rows:
        replay(r)
    write(out / "episodes.jsonl", rows)
    return [
        dict(
            task=r["task_id"],
            passed=r["score"]["passed"],
            reward=r["score"]["reward"],
            steps=r["step_count"],
            reason=r["reason"],
            errors=len(r["errors"]),
        )
        for r in rows
    ]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    a = p.parse_args()
    stats = json.loads((a.run / "metrics.json").read_text("utf8"))
    python = Path(".labmate/sft-env") / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    out = Path(".labmate/student") / uuid4().hex
    print(out, flush=True)
    cmd = [
        str(python),
        "-m",
        "posttrain.cold_eval",
        "--data",
        str(a.data),
        "--run",
        str(a.run),
        "--stdio",
    ]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf8",
        env={**os.environ, "PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1"},
    ) as proc:

        def predict(batch):
            proc.stdin.write(dump(batch) + "\n")
            proc.stdin.flush()
            message = proc.stdout.readline()
            if not message:
                raise RuntimeError("本地推理进程退出")
            return json.loads(message)

        report = play(predict, out, stats["model"], stats["revision"])
        proc.stdin.close()
        if proc.wait(timeout=60):
            raise RuntimeError("推理失败")
    (out / "report.json").write_text(dump(report), "utf8")
    print(report)


if __name__ == "__main__":
    main()
