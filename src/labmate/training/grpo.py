"""训练控制进程持有题库与验证器，模型进程只能收到可见状态和组末标量。"""

import argparse
import json
import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from posttrain.cold import MODEL, REV
from posttrain.data import digest
from posttrain.grpo import advantages
from posttrain.shared import selected

from .courses64 import check_bank
from .data import case, dump, sha
from .env import Environment
from .grounded import request
from .reward71 import evaluate as evaluate_reward
from .runner import replay

TRAIN = "dsp-00-complete mcu-01-static ds-02-missing dsp-03-prediction mcu-04-resume ds-05-record dsp-06-foreign mcu-07-two_part ds-09-exercise dsp-09-history mcu-10-conflict ds-00-injection".split()
DEV = "dsp-11-complete mcu-11-missing ds-11-resume dsp-12-static mcu-12-prediction ds-12-two_part".split()
ROOT = Path(".labmate/grpo")


def plan(n, k, seed, temp, lr):
    if not (1 <= n <= len(TRAIN) and 2 <= k <= 8 and 0.1 <= temp <= 5 and 0 < lr <= 0.002):
        raise ValueError("训练参数越界")
    tasks = ["lab64-" + x for x in TRAIN[:n]]
    dev = ["lab64-" + x for x in DEV]
    for split, ids in (("train", tasks), ("dev", dev)):
        if any(case("oracle", uid)["split"] != split for uid in ids):
            raise ValueError("数据划分污染")
    return dict(
        version="grpo70",
        dataset=check_bank()["checksum"],
        model=MODEL,
        revision=REV,
        tasks=tasks,
        dev=dev,
        k=k,
        seed=seed,
        temperature=temp,
        lr=lr,
        clip=0.2,
        beta=0.02,
        epochs=2,
        reward="r2",
    )


def episode(send, uid, seed, greedy, temperature=0.0):
    with Environment(max_steps=18) as env:
        env.reset(uid, seed)
        env.record.update(provider="student", model=MODEL, revision=REV, temperature=temperature)
        if not greedy:
            send("start")
        log = []
        while not env.done:
            row = request(env.record)
            pred = send("act", row=row, greedy=greedy)
            idx = pred["choice"]
            if type(idx) is not int or not 0 <= idx < len(row["options"]):
                raise ValueError("动作越界")
            action = row["options"][idx]
            log.append(dict(prompt=sha(row), choice=idx, branches=pred["branches"]))
            env.step(action)
        r = env.snapshot()
    replay(r)
    rating = evaluate_reward(r)
    return dict(
        record=r, policy=log, rating=rating, reward=rating["reward"], passed=rating["passed"]
    )


@contextmanager
def backend(run, out, cfg):
    python = Path(".labmate/sft-env") / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    cmd = [str(python), "-m", "posttrain.grpo", str(run), str(out)]
    for k in ("seed", "temperature", "lr"):
        cmd += ["--" + k, str(cfg[k])]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf8",
        env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUTF8": "1"},
    ) as proc:

        def send(op, **kw):
            proc.stdin.write(dump(dict(op=op, **kw)) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("模型进程异常中止")
            return json.loads(line)

        try:
            yield send
        finally:
            proc.stdin.close()
            if proc.wait(timeout=90):
                raise RuntimeError("训练进程非正常结束")


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(dump(data), "utf8")
    tmp.replace(path)


def metrics(rows):
    return dict(
        count=len(rows),
        passed=sum(x["passed"] for x in rows),
        mean=sum(x["reward"] for x in rows) / len(rows),
    )


def checkpoint_hash(folder):
    return [digest(folder / f) for f in ("adapter_model.safetensors", "state.pt")]


def run(run, out, cfg, resume=False, stop=None):
    path = out / "progress.json"
    config = dict(
        cfg,
        adapter=digest(run / "adapter/adapter_model.safetensors"),
        adapter_config=digest(run / "adapter/adapter_config.json"),
    )
    if selected():
        config["device"] = "shared_cuda"
    if resume:
        state = json.loads(path.read_text("utf8"))
        if state["config"] != config:
            raise ValueError("训练配置不一致")
        for index, group in enumerate(state["groups"], 1):
            if (
                group["index"] != index
                or index > len(cfg["tasks"])
                or group["task"] != cfg["tasks"][index - 1]
            ):
                raise ValueError("不连续的组编号")
            folder = out / f"group-{group['index']}"
            if (
                checkpoint_hash(folder) != group["hashes"]
                or digest(folder / "samples.json") != group["records"]
            ):
                raise ValueError("检查点或轨迹被修改")
        if "after" in state:
            if len(state["groups"]) != len(cfg["tasks"]):
                raise ValueError("组数不足")
            return state
    else:
        out.mkdir(parents=True, exist_ok=False)
        state = dict(config=config, groups=[])
        save(path, state)

    def evaluate(stage):
        rows = [episode(send, uid, cfg["seed"], True) for uid in cfg["dev"]]
        save(out / (stage + ".json"), rows)
        state[stage] = metrics(rows)
        print(stage, state[stage], flush=True)
        save(path, state)

    with backend(run, out, cfg) as send:
        done = len(state["groups"])
        if done:
            if send("restore", group=done) != state["groups"][-1]["hashes"]:
                raise ValueError("恢复失败")
        if "before" not in state:
            evaluate("before")
        for i, uid in enumerate(cfg["tasks"], 1):
            if i <= done:
                continue
            if stop and i > stop:
                return state
            folder = out / f"group-{i}"
            if folder.exists():
                # 上次在写入进度前中断，保留残片供审计。
                folder.rename(out / ("partial-" + uuid4().hex))
            rows = [
                episode(send, uid, cfg["seed"] + i * 100 + j, False, cfg["temperature"])
                for j in range(cfg["k"])
            ]
            rewards = [r["reward"] for r in rows]
            info = send("update", rewards=rewards)
            if info["advantages"] != advantages(rewards):
                raise ValueError("组优势不一致")
            hashes = send("save", group=i)
            if hashes != checkpoint_hash(folder):
                raise ValueError("检查点不一致")
            shutil.copyfile(run / "adapter/adapter_config.json", folder / "adapter_config.json")
            save(folder / "samples.json", rows)
            result = dict(
                index=i,
                task=uid,
                **metrics(rows),
                **info,
                rewards=rewards,
                hashes=hashes,
                records=digest(folder / "samples.json"),
            )
            state["groups"].append(result)
            save(path, state)
            print(i, uid, rewards, info["updates"], info["delta"], flush=True)
        evaluate("after")
    return state


def main():
    p = argparse.ArgumentParser()
    p.add_argument("sft", type=Path)
    p.add_argument("--groups", type=int, default=10)
    p.add_argument("--k", type=int, default=4)
    p.add_argument("--seed", type=int, default=702)
    p.add_argument("--temperature", type=float, default=1.6)
    p.add_argument("--lr", type=float, default=0.0001)
    p.add_argument("--stop-after", type=int)
    p.add_argument("--resume", type=Path)
    args = p.parse_args()
    cfg = plan(args.groups, args.k, args.seed, args.temperature, args.lr)
    out = args.resume or ROOT / uuid4().hex
    if out.resolve().parent != ROOT.resolve() or out.is_symlink():
        raise ValueError("训练目录不符")
    print(out, flush=True)
    run(args.sft, out, cfg, bool(args.resume), args.stop_after)


if __name__ == "__main__":
    main()
