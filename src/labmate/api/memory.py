"""作用范围必须精确匹配。候选、过期与存在未决冲突的项目不进入提示词。"""

from contextlib import closing
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import AwareDatetime, Field

from ..journal import directory
from .schemas import Payload, Short
from .store import checked, read_json


class Entry(Payload):
    kind: Literal["working", "episodic", "semantic", "procedural"]
    scope: Literal["global", "course", "experiment", "task"]
    target: str = Field("", max_length=80)
    text: str = Field(min_length=1, max_length=1200)
    topic: Short
    confidence: float = Field(1, ge=0, le=1)
    expires: AwareDatetime | None = None
    confirmed: bool = False
    enabled: bool = True
    version: int = 0


def rows(tasks):
    entries = tasks.db.all("memory")
    seen = {}
    for e in entries:
        expired = e["expires"] and datetime.fromisoformat(
            e["expires"].replace("Z", "+00:00")
        ) <= datetime.now(UTC)
        e["status"] = (
            "disabled"
            if not e["enabled"]
            else "expired"
            if expired
            else "candidate"
            if not e["confirmed"]
            else "active"
        )
        if e["status"] == "active":
            key = (e["scope"], e["target"], e["topic"])
            group = seen.setdefault(key, [])
            group.append(e)
            if len({item["text"] for item in group}) > 1:
                for item in group:
                    item["status"] = "conflict"
    return entries


def recall(tasks, uid, body):
    if not uid or not getattr(body, "memory", False):
        return []
    row = tasks.db.get("tasks", checked(uid))
    if row["demo"]:
        return []
    scopes = {
        "global": "",
        "course": row["course_id"],
        "experiment": row["course_id"] + "/" + row["job"],
        "task": uid,
    }
    result = [
        e for e in rows(tasks) if e["status"] == "active" and e["target"] == scopes[e["scope"]]
    ]
    return [
        e["text"]
        for e in sorted(
            result, key=lambda e: (list(scopes).index(e["scope"]), e["confidence"]), reverse=True
        )[:6]
    ]


def save(tasks, item, uid=None, source="手动创建"):
    from .tasks import clean_input

    with tasks.lock:
        old = tasks.db.get("memory", checked(uid)) if uid else {}
        if item.version != old.get("version", 0):
            raise HTTPException(409, "记忆版本已更新，请刷新")
        now = datetime.now(UTC).isoformat()
        data = item.model_dump(mode="json")
        if item.scope == "global":
            data["target"] = ""
        elif item.scope == "task":
            tasks.db.get("tasks", checked(item.target))
        else:
            cid, _, job = item.target.partition("/")
            tasks.course(cid)
            if (
                item.scope == "experiment"
                and not job.isdigit()
                or item.scope == "course"
                and "/" in item.target
            ):
                raise HTTPException(422, "课程范围填课程编号，实验范围填课程编号/实验编号")
        for k in ("topic", "text"):
            data[k] = clean_input(data[k], tasks.settings())
        history = old.get("history", [])
        if old:
            history.append({k: v for k, v in old.items() if k != "history"})
        data.update(
            id=uid or uuid4().hex,
            version=item.version + 1,
            history=history[-20:],
            source=old.get("source", source),
            created=old.get("created", now),
            updated=now,
        )
        return tasks.db.put("memory", data["id"], data)


def capture(tasks, row, s, answer):
    if row["demo"]:
        return
    uid = s.task_id
    for kind, topic, value in [
        (
            "working",
            "当前进度",
            f"{s.current_step} 步，读取 {len(s.evidence)} 条证据，最近工具 "
            + ",".join(t.name for t in s.tool_history[-3:]),
        ),
        (
            "episodic",
            "任务记录",
            f"{s.status.value} · 修订 {s.revision} · "
            + (answer or row["request"])[:400]
            + " "
            + ",".join(s.errors[-2:])[:160],
        ),
    ]:
        save(
            tasks,
            Entry(kind=kind, scope="task", target=uid, topic=topic + str(s.revision), text=value),
            source="任务 " + uid[:8],
        )
    for text in [answer or row["request"]]:
        if "以后" in text:
            save(
                tasks,
                Entry(
                    kind="procedural",
                    scope="course",
                    target=s.course_id,
                    topic="课程写作偏好",
                    text=text[:1200],
                ),
                source="任务 " + uid[:8],
            )


def mount_memory(app, tasks):
    @app.get("/api/memory")
    def listing():
        return rows(tasks)

    @app.post("/api/memory")
    def add(body: Entry):
        return save(tasks, body)

    @app.patch("/api/memory/{uid}")
    def edit(uid: str, body: Entry):
        return save(tasks, body, uid)

    @app.delete("/api/memory/{uid}")
    def remove(uid: str):
        with tasks.lock, closing(tasks.db.connect()) as db, db:
            db.execute("DELETE FROM kv WHERE kind='memory' AND id=?", (checked(uid),))
        return {"ok": True}

    @app.get("/api/tasks/{uid}/debug")
    def debug(uid: str):
        state = read_json(directory(tasks.root, checked(uid)) / "state.json", {})
        return {
            k: state.get(k)
            for k in (
                "status",
                "executor",
                "strategy",
                "agenda",
                "current_step",
                "revision",
                "token_usage",
                "errors",
                "context_info",
                "elapsed",
                "locked_evidence",
                "retrieval_details",
                "available_tools",
                "cost",
                "skill",
                "updates",
                "evidence_ids",
                "tool_history",
                "conflicts",
            )
        }
