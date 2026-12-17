"""本地元数据。单条写入在 SQLite 事务内完成，任务正文仍由 Journal 管理。"""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException

from ..journal import snapshot_lock
from ..materials import is_link


def ordinary(path: Path) -> Path:
    if path.is_symlink() or (
        path.exists() and (is_link(path) or not path.is_file() or path.stat().st_nlink != 1)
    ):
        raise ValueError("不允许读取或覆盖链接文件")
    return path


def checked(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise HTTPException(404, "找不到该记录")
    return value


class Store:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.base = self.root / ".labmate"
        self.base.mkdir(exist_ok=True)
        if is_link(self.base):
            raise ValueError("缓存目录不能是链接")
        self.path = ordinary(self.base / "workspace.sqlite3")
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                "CREATE TABLE IF NOT EXISTS kv (kind TEXT,id TEXT,data TEXT, PRIMARY KEY(kind,id))"
            )

    def connect(self):
        return sqlite3.connect(ordinary(self.path), timeout=12)

    def all(self, kind: str):
        with closing(self.connect()) as db:
            return [
                json.loads(r[0])
                for r in db.execute("SELECT data FROM kv WHERE kind=? ORDER BY rowid DESC", (kind,))
            ]

    def get(self, kind, key, required=True):
        with closing(self.connect()) as db:
            row = db.execute("SELECT data FROM kv WHERE kind=? AND id=?", (kind, key)).fetchone()
        if not row and required:
            raise HTTPException(404, "记录不存在")
        return json.loads(row[0]) if row else None

    def put(self, kind, key, item):
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO kv VALUES(?,?,?)",
                (kind, key, json.dumps(item, ensure_ascii=False)),
            )
        return item


def read_json(path, default=None):
    with snapshot_lock(path.parent.name):
        if not ordinary(path).is_file():
            return default
        return json.loads(path.read_text("utf8"))
