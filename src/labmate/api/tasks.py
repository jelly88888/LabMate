"""工作台任务对应 Session 及 runs 下相同编号的日志，进程重启后可重新装载。"""

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException

from ..course import courses, safe_dir
from ..executors import execute
from ..journal import directory, restore, snapshot_lock
from ..knowledge import Library
from ..models import Status
from ..providers.multimodal import MultiProvider
from ..rag import configure_local
from ..session import Session
from .memory import capture, recall
from .options import consume, settings
from .store import Store, checked, read_json


def clean_input(value, settings):
    key = settings.api_key.get_secret_value()
    if key:
        value = value.replace(key, "[REDACTED]")
    return re.sub(r"(?i)\bBearer\s+[\w.~+/=-]+|\bsk-[A-Za-z0-9_-]{10,}", "[REDACTED]", value)


def now():
    return datetime.now(UTC).isoformat()


class Tasks:
    def __init__(self, root):
        self.db = Store(root)
        self.root = self.db.root
        self.lock = threading.RLock()
        self.active = {}
        self.live = {}
        self.permits = {}
        self.secret = ""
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
        return settings(self)

    def create(self, body):
        if self.course(body.course_id).archived:
            raise HTTPException(409, "课程已归档")
        if not body.demo:
            safe_dir(self.root, "courses", body.course_id, "jobs", body.job).mkdir(
                parents=True, exist_ok=True
            )
        body = body.model_copy(update={"request": clean_input(body.request, self.settings())})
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
        with snapshot_lock(uid):
            summary = read_json(path / "run_summary.json", {})
            return {**row, "summary": summary, "trace": read_json(path / "trace.json", [])}

    def start(self, uid, body):
        with self.lock:
            row = self.db.get("tasks", checked(uid))
            if uid in self.active:
                raise HTTPException(409, "任务正在执行")
            cfg = self.settings()
            approved = None
            if body.online:
                if not body.authorization:
                    raise HTTPException(403, "请先授权在线服务")
                approved = Library(
                    self.root,
                    self.course(row["course_id"]),
                    row["job"],
                    row["demo"],
                    chunking=body.chunking,
                    secret=cfg.api_key.get_secret_value(),
                )
                consume(self, cfg, body.authorization, approved, uid, body)
            elif body.vision or body.embeddings:
                raise HTTPException(403, "未授权在线服务")
            if row["archived"]:
                raise HTTPException(409, "请先取消归档")
            if body.answer:
                body = body.model_copy(update={"answer": clean_input(body.answer, cfg)})
                row["messages"].append({"role": "user", "text": body.answer})
            memories = recall(self, uid, body)
            row.update(
                executor=body.executor,
                strategy="react" if body.online and body.strategy == "offline" else body.strategy,
                status="running",
                error=None,
                active_model=cfg.model if body.online else "offline-rules-v2",
            )
            self.save(row)
            stop = self.active[uid] = threading.Event()
            self.pool.submit(self.worker, row, body, stop, cfg, approved, memories)
            return {"id": uid, "status": "running"}

    def worker(self, row, body, stop, cfg, approved, memories):
        uid = row["id"]
        try:
            from time import perf_counter

            started = perf_counter()
            lib = approved or Library(
                self.root,
                self.course(row["course_id"]),
                row["job"],
                row["demo"],
                chunking=body.chunking,
                secret=cfg.api_key.get_secret_value(),
            )
            if not body.embeddings:
                configure_local(lib, body.local_retrieval, root=self.root)
            old = (
                restore(self.root, uid)
                if (directory(self.root, uid) / "state.json").exists()
                else None
            )
            from ..skills import select_skill

            selected = select_skill(
                row["course_id"], row["request"] + " " + body.answer, body.skill
            )
            rt = Session(
                self.root,
                lib,
                row["request"],
                settings=cfg,
                executor=body.executor,
                strategy=row["strategy"],
                memories=memories,
                skill=selected,
                previous=old,
                answer=body.answer,
                task_id=uid,
                provider=MultiProvider(cfg, confirmed=True) if approved else None,
                vision=body.vision,
                embeddings=body.embeddings,
            )
            s = rt.state

            def publish(row):
                import json

                with self.lock:
                    self.live[uid].append(json.loads(rt.store.safe_json(row)))

            with self.lock:
                self.live[uid] = list(rt.store.trace)
            rt.store.publish = publish
            rt.store.event(
                s,
                "scan",
                started,
                action=f"扫描 {len(lib.docs)} 份材料，解析 {lib.changed} 份，复用 {lib.cache_hits} 份",
            )
            execute(rt, stop)
            if body.memory:
                capture(self, row, s, body.answer)
            if stop.is_set() and s.status == Status.RUNNING:
                rt.store.event(
                    s, "cancel", perf_counter(), status="cancelled", action="已停止，保留最近进度"
                )
                rt.store.save(s)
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
                self.live.pop(uid, None)

    def cancel(self, uid):
        with self.lock:
            if checked(uid) not in self.active:
                raise HTTPException(409, "任务已结束")
            self.active[uid].set()
            return {"status": "stopping"}
