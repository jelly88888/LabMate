"""向量按文件版本、检索单元和模型隔离。推理期间不持有 SQLite 写锁。"""

import json
import math
import sqlite3
from contextlib import closing
from typing import Protocol


class VectorStore(Protocol):
    def get(self, model: str, ids: list[str]) -> dict[str, list[float]]: ...
    def put(self, model: str, rows: list[tuple[str, str, str, list[float]]]) -> None: ...


def synchronize(conn, scope, files, *, prune=True):
    """只回收已经完整枚举的挂载范围。旧任务中的历史证据存放在 Journal。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS rag_files(id TEXT PRIMARY KEY,scope TEXT,version TEXT)"
    )
    conn.execute("""CREATE TABLE IF NOT EXISTS rag_vectors(
        model TEXT,unit TEXT,doc TEXT,value TEXT,PRIMARY KEY(model,unit))""")
    conn.execute("CREATE INDEX IF NOT EXISTS rag_doc_idx ON rag_vectors(doc)")
    previous = dict(conn.execute("SELECT id,version FROM rag_files WHERE scope=?", (scope,)))
    for doc, version in previous.items():
        if (prune or doc in files) and files.get(doc) != version:
            conn.execute("DELETE FROM rag_vectors WHERE doc=?", (doc,))
            if doc not in files:
                conn.execute("DELETE FROM docs WHERE id=?", (doc,))
                conn.execute("DELETE FROM rag_files WHERE id=?", (doc,))
    conn.executemany(
        "INSERT OR REPLACE INTO rag_files VALUES(?,?,?)",
        [(key, scope, version) for key, version in files.items() if previous.get(key) != version],
    )


class SQLiteVectorStore:
    def __init__(self, path):
        self.path = path

    def connect(self):
        from ..materials import is_link

        if is_link(self.path) or self.path.stat().st_nlink != 1:
            raise ValueError("向量库路径无效")
        return sqlite3.connect(self.path, timeout=20)

    def get(self, model, ids):
        found = {}
        with closing(self.connect()) as conn:
            for i in range(0, len(ids), 400):
                group = ids[i : i + 400]
                slots = ",".join("?" for _ in group)
                for key, value in conn.execute(
                    f"SELECT unit,value FROM rag_vectors WHERE model=? AND unit IN ({slots})",
                    (model, *group),
                ):
                    found[key] = json.loads(value)
        return found

    def put(self, model, rows):
        payload = []
        for unit, doc, version, vec in rows:
            if not vec or any(not math.isfinite(v) for v in vec) or not any(vec):
                raise ValueError("无效向量")
            payload.append((model, unit, doc, json.dumps(vec, allow_nan=False), doc, version))
        with closing(self.connect()) as conn, conn:
            # 查询过程中若另一个会话更新了文件，只返回本次快照，不把旧向量写回。
            conn.executemany(
                """INSERT OR REPLACE INTO rag_vectors(model,unit,doc,value)
                SELECT ?,?,?,? WHERE EXISTS(SELECT 1 FROM rag_files WHERE id=? AND version=?)""",
                payload,
            )
