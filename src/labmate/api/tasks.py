"""工作台任务对应 Session 及 runs 下相同编号的日志，进程重启后可重新装载。"""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException

from ..config import Settings
from ..course import courses, safe_dir
from ..journal import directory, restore
from ..knowledge import Library
from ..models import Status
from ..session import Session
from .store import Store, checked, read_json


def now():
    return datetime.now(UTC).isoformat()


class Tasks:
    def __init__(self, root):
        self.db = Store(root)
        self.root = self.db.root
        self.lock = threading.RLock()
        self.active = {}
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="labmate")
        for item in self.db.all("tasks"):
            if item["status"] == "running":
                item["status"] = "interrupted"
                self.save(item)

    def close(self):
        with self.lock:
            for stop in self.active.values():
                stop.set()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def save(self, row):
        row["updated"] = now()
        return self.db.put("tasks", row["id"], row)

    def course(self, cid):
        course = courses(self.root).get(cid)
        if not course:
            raise HTTPException(404, "课程不存在")
        return course

    def settings(self):
        return Settings.load(self.root / ".env")

    def create(self, body):
        if self.course(body.course_id).archived:
            raise HTTPException(409, "课程已归档")
        if not body.demo:
            safe_dir(self.root, "courses", body.course_id, "jobs", body.job).mkdir(
                parents=True, exist_ok=True
            )
        uid = uuid4().hex
        return self.save(
            {
                "id": uid,
                **body.model_dump(),
                "status": "initialized",
                "archived": False,
                "messages": [{"role": "user", "text": body.request}],
                "created": now(),
            }
        )

    def detail(self, uid):
        row = self.db.get("tasks", checked(uid))
        path = directory(self.root, uid)
        summary = read_json(path / "run_summary.json", {})
        return {**row, "summary": summary, "trace": read_json(path / "trace.json", [])}

    def start(self, uid, body):
        with self.lock:
            row = self.db.get("tasks", checked(uid))
            if uid in self.active:
                raise HTTPException(409, "任务正在执行")
            if body.online or body.vision or body.embeddings:
                raise HTTPException(403, "未授权在线服务")
            if row["archived"]:
                raise HTTPException(409, "请先取消归档")
            if body.answer:
                row["messages"].append({"role": "user", "text": body.answer})
            row.update(status="running", error=None)
            self.save(row)
            stop = self.active[uid] = threading.Event()
            self.pool.submit(self.worker, row, body, stop)
            return {"id": uid, "status": "running"}

    def worker(self, row, body, stop):
        uid = row["id"]
        try:
            cfg = self.settings()
            lib = Library(
                self.root,
                self.course(row["course_id"]),
                row["job"],
                row["demo"],
                secret=cfg.api_key.get_secret_value(),
            )
            old = (
                restore(self.root, uid)
                if (directory(self.root, uid) / "state.json").exists()
                else None
            )
            rt = Session(
                self.root,
                lib,
                row["request"],
                settings=cfg,
                previous=old,
                answer=body.answer,
                task_id=uid,
            )
            s = rt.state
            while s.status == Status.RUNNING and not stop.is_set():
                rt.step()
            row["status"] = (
                "cancelled" if stop.is_set() and s.status == Status.RUNNING else s.status.value
            )
            row["messages"].append(
                {
                    "role": "agent",
                    "status": row["status"],
                    "text": s.pending_question or "",
                    "completed": len(s.completed_requirements),
                    "total": len(s.task_requirements),
                    "revision": s.revision,
                }
            )
            if s.errors:
                row["error"] = rt.store.clean(s.errors[-1])
        except Exception as exc:
            row.update(status="failed", error=type(exc).__name__)
        finally:
            with self.lock:
                self.save(row)
                self.active.pop(uid, None)

    def cancel(self, uid):
        with self.lock:
            if checked(uid) not in self.active:
                raise HTTPException(409, "任务已结束")
            self.active[uid].set()
            return {"status": "stopping"}
