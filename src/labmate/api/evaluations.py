"""评测仅读取随项目提供的脱敏场景，不访问个人课程。"""

import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi import HTTPException

from .. import __version__
from ..benchmark import benchmark
from .store import checked, read_json
from .tasks import now


def mount_evaluations(app, tasks):
    project = Path(__file__).resolve().parents[3]
    folder = project / "evals"
    lock = threading.Lock()

    def load(uid):
        if uid == "v1":
            data = read_json(folder / "results.json")
            return {
                "id": uid,
                "version": "0.1",
                "summary": {"cases": data["total"], "passed": data["passed"]},
                "rows": data["results"],
            }
        data = (
            read_json(folder / "v2" / "results.json")
            if uid == "v2"
            else tasks.db.get("evaluations", checked(uid))
        )
        return {
            "id": uid,
            "version": data["version"],
            "created": data.get("created"),
            "summary": data["summary"],
            "rows": [r for group in data["groups"].values() for r in group["rows"]],
        }

    @app.get("/api/evaluations")
    def listing():
        return [
            {k: v for k, v in data.items() if k in {"version", "id", "created", "summary"}}
            for data in [*tasks.db.all("evaluations"), load("v2"), load("v1")]
        ]

    @app.get("/api/evaluations/{uid}")
    def detail(uid: str):
        data = load(uid)
        cases = (
            read_json(folder / "cases.json")
            if uid == "v1"
            else [
                c
                for name in ["cases", "holdout"]
                for c in read_json(folder / "v2" / (name + ".json"))["cases"]
            ]
        )
        lookup = {c["id"]: c for c in cases}
        for row in data["rows"]:
            row["sample"] = lookup.get(row["id"])
        return data

    @app.post("/api/evaluations/run")
    def run():
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "已有评测正在进行")
        try:
            with TemporaryDirectory(prefix="labmate_eval_") as tmp:
                benchmark(project, output_dir=Path(tmp))
                data = read_json(Path(tmp) / "results.json")
            uid = uuid4().hex
            data.update(id=uid, version=__version__, created=now())
            tasks.db.put("evaluations", uid, data)
            return {"id": uid, "summary": data["summary"]}
        finally:
            lock.release()
