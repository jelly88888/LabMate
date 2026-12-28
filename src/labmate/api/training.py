"""只显示本地训练任务的非敏感摘要，不返回原始对话。"""

import json
import re

from ..materials import is_link
from ..training.data import sha
from .store import ordinary


def mount_training(app, tasks):
    @app.get("/api/training/grpo")
    def grpo_monitor():
        from .monitor import recent as runs

        return runs(tasks.db.base / "grpo")

    @app.get("/api/training")
    def recent():
        root = tasks.db.base / "training"
        if not root.is_dir() or is_link(root):
            return []
        rows = []
        folders = []
        for entry in root.iterdir():
            if is_link(entry) or not entry.is_dir():
                continue
            if re.fullmatch("batch-[0-9a-f]{16}", entry.name):
                folders.extend(x for x in entry.iterdir() if re.fullmatch("[0-9]{3}", x.name))
            elif re.fullmatch("[a-f0-9]{32}", entry.name):
                folders.append(entry)
        for folder in folders:
            if is_link(folder) or not folder.is_dir():
                continue
            file = ordinary(folder / "episodes.jsonl")
            if not file.is_file():
                continue
            with file.open(encoding="utf8") as f:
                for line in f:
                    try:
                        row = json.loads(line)
                        if row.pop("hash") != sha(row):
                            continue
                        rows.append(
                            {
                                k: row[k]
                                for k in (
                                    "task_id",
                                    "episode_id",
                                    "provider",
                                    "split",
                                    "reason",
                                    "step_count",
                                    "score",
                                )
                            }
                            | {"time": file.stat().st_mtime}
                        )
                    except (KeyError, ValueError, TypeError):
                        continue
        return sorted(rows, key=lambda r: -r["time"])[:250]
