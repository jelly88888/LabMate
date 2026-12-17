"""只按已有任务编号提供报告与修订，不接受客户端文件路径。"""

import re
from datetime import UTC, datetime

from fastapi import HTTPException

from ..domain import SessionState
from ..draft import markdown
from ..journal import directory, snapshot_lock
from ..materials import is_link
from .store import checked, ordinary, read_json


def legacy(tasks):
    base = tasks.root / "runs"
    if not base.exists() or is_link(base):
        return []
    known = {r["id"] for r in tasks.db.all("tasks")}
    result = []
    for path in base.iterdir():
        if (
            not re.fullmatch(r"[0-9a-f]{32}", path.name)
            or path.name in known
            or is_link(path)
            or not path.is_dir()
        ):
            continue
        task = read_json(path / "task.json")
        summary = read_json(path / "run_summary.json")
        if not task or not summary or task.get("task_id") != path.name:
            continue
        result.append(
            {
                "id": path.name,
                "request": task["user_request"],
                "course_id": task["course_id"],
                "job": task["experiment_id"],
                "demo": task.get("demo", False),
                "archived": False,
                "status": "interrupted"
                if summary["status"] in {"running", "planning"}
                else summary["status"],
                "updated": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
                "messages": [{"role": "user", "text": task["user_request"]}],
                "legacy": True,
            }
        )
    return sorted(result, key=lambda r: r["updated"], reverse=True)


def mount_reports(app, tasks):
    @app.get("/api/cli-tasks")
    def cli():
        return legacy(tasks)

    @app.post("/api/cli-tasks/{uid}/attach")
    def attach(uid: str):
        row = next((r for r in legacy(tasks) if r["id"] == checked(uid)), None)
        if not row:
            raise HTTPException(404, "找不到对应的本地记录")
        row.pop("legacy")
        return tasks.save(row)

    @app.get("/api/tasks/{uid}/report")
    def report(uid: str, revision: int | None = None):
        with snapshot_lock(uid):
            return read_report(uid, revision)

    def read_report(uid, revision):
        task = tasks.db.get("tasks", checked(uid))
        path = directory(tasks.root, uid)
        revisions = {
            int(p.name.split("-")[1]): p
            for p in path.glob("revision-*.json")
            if re.fullmatch(r"revision-\d+-[0-9a-f]{8}\.json", p.name)
        }
        if revision is not None:
            if revision not in revisions:
                raise HTTPException(404, "没有对应修订")
            state = SessionState.model_validate_json(ordinary(revisions[revision]).read_bytes())
            snapshot = ordinary(revisions[revision].with_suffix(".md"))
            text = (
                snapshot.read_text("utf8")
                if snapshot.is_file()
                else markdown(state, tasks.course(task["course_id"]))
            )
            return {
                "markdown": text,
                "evidence": list(state.evidence.values()),
                "requirements": state.task_requirements,
                "conflicts": state.conflicts,
                "versions": sorted(revisions),
                "revision": revision,
                "done": len(state.completed_requirements),
                "manifest": state.manifest,
            }
        state = read_json(path / "state.json", {})
        draft = ordinary(path / "review.md")
        return {
            "markdown": draft.read_text("utf8") if draft.exists() and state.get("draft") else "",
            "evidence": list(state.get("evidence", {}).values()),
            "requirements": state.get("task_requirements", []),
            "conflicts": state.get("conflicts", []),
            "versions": sorted(revisions),
            "revision": state.get("revision", 0),
            "done": len(state.get("completed_requirements", [])),
            "manifest": state.get("manifest", {}),
        }

    def artifact(name):
        def fetch(uid: str):
            tasks.db.get("tasks", checked(uid))
            return read_json(directory(tasks.root, uid) / (name + ".json"), [])

        return fetch

    for name in ("trace", "evidence", "requirements", "conflicts"):
        app.add_api_route("/api/tasks/{uid}/" + name, artifact(name), methods=["GET"], name=name)
