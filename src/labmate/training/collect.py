"""顺序采集。每题完成立即落盘，恢复时不重复发送。"""

import argparse
import getpass
import json
import os
from pathlib import Path
from uuid import uuid4

from ..config import Settings
from ..materials import is_link as linked
from .bailian import MODELS, URL, Quota
from .data import check, dump, load, sha
from .env import GUIDANCE, PROFILE
from .runner import replay, rollout, write

PILOT = """dsp-fft-normal mcu-led-normal ds-dfs-normal dsp13-dispute
mcu-led-conflict ds-search-missing_result dsp13-corrected mcu-led-still
ds-graph-list dsp-iir-missing_result mcu-bridge-missing_code ds-search-complexity
dsp-fft-padding mcu-button-question ds-dfs-conflict dsp-window-injection
mcu-systick-supplement ds-sort-multi dsp-fft-ambiguous mcu-usart-noise
ds-tree-lectures dsp-fft-supplement mcu-servo-normal ds-graph-matrix""".split()


def is_link(path):
    return path.is_symlink() or (path.exists() and linked(path))


def plan(tasks, role, seed, temperature, tokens):
    if tasks and all(k.startswith("lab61-") for k in tasks):
        from .curriculum import check_bank, corpus

        manifest = check_bank()
        oracle = corpus()["oracle"]
    else:
        manifest = check()
        oracle = load("oracle")
    if (
        not tasks
        or len(set(tasks)) != len(tasks)
        or any(oracle.get(t, {}).get("split") != "train" for t in tasks)
    ):
        raise ValueError("仅允许不重复的训练集合成题")
    if not 0 <= temperature <= 2 or not 1 <= tokens <= 1000000:
        raise ValueError("温度或额度无效")
    return dict(
        tasks=tasks,
        model=MODELS[role],
        profile=PROFILE,
        prompt=sha(GUIDANCE),
        seed=seed,
        temperature=temperature,
        tokens=tokens,
        dataset=manifest["checksum"],
    )


def collect(cfg, key):
    role = next((k for k, v in MODELS.items() if v == cfg["model"]), None)
    if role is None or not key:
        raise ValueError("模型或密钥无效")
    if cfg != plan(cfg["tasks"], role, cfg["seed"], cfg["temperature"], cfg["tokens"]):
        raise ValueError("采集只允许当前版本训练题和锁定配置")
    root = Path(".labmate")
    quota = Quota(root, cfg["tokens"])
    group = "teachers62" if cfg["tasks"][0].startswith("lab61-") else "training"
    folder = root / group / ("batch-" + sha(cfg)[:16])
    if is_link(folder.parent) or is_link(folder):
        raise ValueError("拒绝链接")
    folder.mkdir(parents=True, exist_ok=True)
    spec = folder / "plan.json"
    if not spec.exists():
        spec.write_text(dump(cfg), "utf8")
    if is_link(spec) or spec.read_text("utf8") != dump(cfg):
        raise ValueError("计划已修改")
    print(folder, flush=True)
    settings = Settings(
        api_key=key,
        base_url=URL,
        model=cfg["model"],
        max_retries=0,
        max_output=1536,
        max_requests=18,
    )
    # 同一计划只允许一个采集进程，异常退出后应先检查未结算预占。
    lock = folder / "active.lock"
    lock.touch(exist_ok=False)
    try:
        for i, uid in enumerate(cfg["tasks"]):
            dest = folder / f"{i:03}/episodes.jsonl"
            if is_link(dest.parent) or is_link(dest):
                raise ValueError("拒绝链接")
            if dest.exists():
                r = json.loads(dest.read_text("utf8"))
                replay(r)
                if (r["model"], r["task_id"], r["seed"]) != (cfg["model"], uid, cfg["seed"]) or r[
                    "reason"
                ] == "provider_error":
                    raise ValueError("检查历史失败或计划不匹配")
                quota.reserved += sum(u["total_tokens"] for u in r["usage"])
                continue
            if (folder / "pause").exists():
                print("按本地暂停标记停止，已完成记录已保留")
                break
            if quota.remaining(cfg["model"]) < 65000:
                print("剩余预算不足以安全启动下一题")
                break
            r = rollout(
                uid,
                seed=cfg["seed"],
                provider="teacher",
                settings=settings,
                confirmed=True,
                revision=cfg["model"],
                bailian=quota,
                temperature=cfg["temperature"],
                max_steps=18,
            )
            # 暂存文件必须和目标同卷，意外终止时不会把半条记录当成可恢复样本。
            tmp = dest.with_name(uuid4().hex + ".partial")
            write(tmp, [r])
            tmp.rename(dest)
            print(
                uid, r["reason"], r["score"]["reward"], r["errors"][:2], quota.reserved, flush=True
            )
            if quota.error or r["reason"] == "provider_error":
                raise SystemExit(quota.error or "provider_error")
            replay(r)
    finally:
        lock.unlink()
    return folder


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tasks", nargs="+", default=PILOT)
    p.add_argument("--role", choices=MODELS, default="primary")
    p.add_argument("--seed", type=int, default=501)
    p.add_argument("--temperature", type=float, default=0)
    p.add_argument("--tokens", type=int, default=800000)
    p.add_argument("--confirm-free-only", action="store_true")
    a = p.parse_args()
    cfg = plan(a.tasks, a.role, a.seed, a.temperature, a.tokens)
    print(dump(cfg), flush=True)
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
