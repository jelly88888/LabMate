"""百炼合成训练试跑。额度只计本入口，实际免费余额由百炼控制台管理。"""

import argparse
import getpass
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from ..api.store import ordinary
from ..config import Settings
from ..materials import is_link
from ..providers import ProviderError
from ..providers.multimodal import MultiProvider
from .data import check, load
from .runner import rollout, write

URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
MODELS = {
    "primary": "deepseek-v4.1-flash-1214",
    "secondary": "qwen4-max",
    "kimi": "kimi-k3.1-pro",
    "previous": "deepseek-v4.1-flash-1017",
}


class Quota:
    def __init__(self, folder, limit=100000):
        if not 1 <= limit <= 1000000:
            raise ValueError("额度必须在 1 至 100 万之间")
        folder.mkdir(exist_ok=True)
        if is_link(folder):
            raise ValueError("拒绝链接目录")
        self.db = ordinary(folder / "teacher_usage.sqlite3")
        self.limit = limit
        self.reserved = 0
        self.error = None

    def remaining(self, model):
        """取本次上限与本机累计上限的较小值。仅作为预检，实际扣减仍在事务内。"""
        with closing(sqlite3.connect(ordinary(self.db))) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS quota(model TEXT PRIMARY KEY,used INTEGER)")
            row = db.execute("SELECT used FROM quota WHERE model=?", (model,)).fetchone()
        return max(0, min(self.limit - self.reserved, 1000000 - (row[0] if row else 0)))

    def debit(self, model, amount, *, settle=False):
        with closing(sqlite3.connect(ordinary(self.db))) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS quota(model TEXT PRIMARY KEY,used INTEGER)")
            row = db.execute("SELECT used FROM quota WHERE model=?", (model,)).fetchone()
            total = (row[0] if row else 0) + amount
            if not settle and (total > 1000000 or self.reserved + amount > self.limit):
                self.error = "token_limit"
                raise ProviderError(self.error)
            db.execute("INSERT OR REPLACE INTO quota VALUES(?,?)", (model, total))
            self.reserved += amount


class Teacher(MultiProvider):
    def __init__(self, cfg, quota, transport=None):
        if (
            cfg.base_url != URL
            or cfg.model not in MODELS.values()
            or cfg.max_retries
            or cfg.tool_protocol != "native"
        ):
            raise PermissionError("百炼仅允许指定地址、模型和原生工具，关闭自动重试")
        self.quota = quota
        super().__init__(cfg, confirmed=True, transport=transport)

    def post(self, route, body):
        if route != "chat/completions" or body["model"] != self.model:
            raise PermissionError("超出教师范围")
        if self.quota.error:
            raise ProviderError(self.quota.error)
        body = {**body, "enable_thinking": False}
        # 按序列化字节和最大输出预占。超时或无计量时不返还额度。
        reserve = (
            len(json.dumps(body, ensure_ascii=False).encode()) + 2048 + self._settings.max_output
        )
        self.quota.debit(self.model, reserve)
        try:
            result = super().post(route, body)
        except ProviderError as exc:
            self.quota.error = str(exc)
            raise
        usage = self.requests[-1]["usage"] or {}
        total = usage.get("total_tokens")
        if not total:
            self.quota.error = "missing_usage"
        else:
            self.quota.debit(self.model, total - reserve, settle=True)
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=MODELS, default="primary")
    parser.add_argument("--task", default="dsp-fft-normal")
    parser.add_argument("--tokens", type=int, default=100000)
    parser.add_argument(
        "--confirm-free-only",
        action="store_true",
        help="已在百炼开启免费额度用完即停，并允许发送此合成题",
    )
    args = parser.parse_args()
    check()
    if load("oracle").get(args.task, {}).get("split") != "train":
        parser.error("只允许训练集合成题")
    model = MODELS[args.role]
    print(model, args.task, "本次 Token 上限", args.tokens)
    if not args.confirm_free_only:
        print("预览，未发送。请在百炼确认剩余额度及用完即停开关。")
        return
    quota = Quota(Path(".labmate"), args.tokens)
    key = os.getenv("DASHSCOPE_API_KEY")
    if not key:
        if not sys.stdin.isatty():
            parser.error("请在交互终端输入新密钥")
        key = getpass.getpass("百炼 API Key（仅本进程使用）: ").strip()
    if not key:
        parser.error("未提供密钥")
    cfg = Settings(
        api_key=key, base_url=URL, model=model, max_retries=0, max_output=2048, max_requests=18
    )
    record = rollout(
        args.task,
        provider="teacher",
        settings=cfg,
        confirmed=True,
        revision=model,
        bailian=quota,
        max_steps=18,
    )
    dest = Path(".labmate/training") / uuid4().hex / "episodes.jsonl"
    write(dest, [record])
    print(
        dest,
        record["reason"],
        "奖励",
        record["score"]["reward"],
        "已用或预占",
        quota.reserved,
        quota.error or "",
    )
    if quota.error or not record["score"]["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    # 与 runner 共享同一模块中的 Quota，避免 -m 入口产生第二个类身份。
    from .bailian import main as run_cli

    run_cli()
