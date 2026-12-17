"""SSE 以持久化轨迹的顺序为游标，重连时只发送未见事件。"""

import asyncio
import json

from fastapi import Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from ..journal import directory
from .store import checked, read_json


def mount_events(app, tasks):
    @app.get("/api/tasks/{uid}/events")
    async def events(uid: str, request: Request, after: int = 0):
        tasks.db.get("tasks", checked(uid))
        cursor = max(0, after, int(request.headers.get("last-event-id", "0")))

        async def generate():
            nonlocal cursor
            while not await request.is_disconnected():
                item = await run_in_threadpool(tasks.db.get, "tasks", uid)
                with tasks.lock:
                    rows = list(tasks.live.get(uid, []))
                if not rows:
                    rows = await run_in_threadpool(
                        read_json, directory(tasks.root, uid) / "trace.json", []
                    )
                for i, row in enumerate(rows[cursor:], cursor + 1):
                    yield f"id: {i}\ndata: {json.dumps(row, ensure_ascii=False)}\n\n"
                    cursor = i
                if item["status"] != "running":
                    yield "event: settled\ndata: " + json.dumps({"status": item["status"]}) + "\n\n"
                    break
                await asyncio.sleep(0.08)

        return StreamingResponse(
            generate(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )
