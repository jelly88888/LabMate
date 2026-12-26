"""仅在本地白名单内进行检索实验，不读取远端服务配置或上传材料。"""

from itertools import islice
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from ..journal import directory
from ..rag import configure_local
from ..rag.models import CROSS, DENSE, available
from .catalog import library
from .schemas import CourseKey, Job, Payload, Short
from .store import checked, read_json


class Scope(Payload):
    course_id: CourseKey
    job: Job | None = None
    demo: bool = False
    chunking: Literal["fixed", "recursive", "structure", "parent_child"] = "structure"


class Preview(Scope):
    offset: int = Field(0, ge=0, le=10_000_000)
    limit: int = Field(8, ge=1, le=30)


class Query(Scope):
    query: Short
    mode: Literal["bm25", "dense", "hybrid", "rerank"] = "hybrid"
    task_id: str | None = None
    top_k: int = Field(5, ge=1, le=20)
    rewrite: bool = False
    multi: bool = False


def load_scope(tasks, body):
    return library(tasks, body.course_id, body.job, body.demo, chunking=body.chunking)


def references(tasks, body):
    """只关联所选任务快照中的已验证引用，实验室重新排名不会改写任务。"""
    if not body.task_id:
        return {}
    uid = checked(body.task_id)
    row = tasks.db.get("tasks", uid)
    if (row["course_id"], row["job"], row["demo"]) != (body.course_id, body.job, body.demo):
        raise HTTPException(404, "该任务不属于当前检索范围")
    state = read_json(directory(tasks.root, uid) / "state.json", {})
    if not state.get("cited"):
        return {}
    cited = set(state.get("evidence", {})) - set(state.get("stale_ids", []))
    sections = {}
    for line in state.get("draft", []):
        for key in line["evidence_ids"]:
            if key in cited:
                sections.setdefault(key, set()).add(line["section"])
    return {key: sorted(names) for key, names in sections.items()}


def origin(ev):
    return {
        "path": ev.file_path,
        "location": ev.location,
        "heading": ev.metadata.get("heading"),
        "method": ev.extraction_method,
        "needs_review": bool(ev.metadata.get("needs_review")),
    }


def mount_rag(app, tasks):
    @app.get("/api/rag/status")
    def status():
        path = Path(__file__).resolve().parents[3] / "evals" / "rag" / "results.json"
        data = read_json(path, {})
        runs = [{k: v for k, v in row.items() if k != "details"} for row in data.get("runs", [])]
        return {
            "dense": available(tasks.root, DENSE),
            "reranker": available(tasks.root, CROSS),
            "document_count": data.get("document_count"),
            "runs": runs,
        }

    @app.post("/api/rag/chunks")
    def preview(body: Preview):
        lib = load_scope(tasks, body)
        rows = islice(lib.units.values(), body.offset, body.offset + body.limit)
        return {
            "total": len(lib.units),
            "parents": len(lib.parts),
            "documents": len(lib.docs),
            "items": [
                {
                    **origin(lib.parts[u.evidence_id]),
                    "evidence_id": u.evidence_id,
                    "begin": u.start,
                    "end": u.end,
                    "match": u.text,
                }
                for u in rows
            ],
        }

    @app.post("/api/rag/search")
    def search(body: Query):
        adopted = references(tasks, body)
        lib = load_scope(tasks, body)
        configure_local(lib, body.mode, root=tasks.root, rewrite=body.rewrite, multi=body.multi)
        hits = lib.search(body.query, body.top_k)
        trace = lib.explanation
        for item, ev in zip(trace["items"], hits, strict=True):
            item.update(**origin(ev), context=ev.content, sections=adopted.get(ev.evidence_id, []))
        keys = {key for board in trace["stages"].values() for key in board}
        return {
            **trace,
            "origins": {key: origin(lib.parts[key]) for key in keys},
            "adopted": [
                {**origin(lib.parts[key]), "evidence_id": key, "sections": names}
                for key, names in adopted.items()
                if key in lib.parts
            ],
        }
