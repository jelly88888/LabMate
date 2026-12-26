"""本地评测中心。题集固定，重跑不得复用付费授权。"""

import json
import threading
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, StrictBool

from ..bench import AXES, DATA, REASONS, RunConfig, checked_labels, metrics, samples
from ..benchmark import benchmark_v3
from .options import consume, issue
from .schemas import Payload
from .store import checked, read_json
from .tasks import now


class Request(Payload):
    config: RunConfig
    axis: str = ""
    authorization: str = ""
    source: str = ""
    group: int = Field(0, ge=0, lt=4)


class TokenScope(Payload):
    request: dict
    dataset: str


class Annotation(Payload):
    mark: str = Field("", max_length=400)
    failure: str = ""
    supported: list[StrictBool] | None = None
    hallucinated: list[StrictBool] | None = None


def scope(request, selected):
    return TokenScope(
        request=request.model_dump(exclude={"authorization"}),
        dataset=sha256(json.dumps(selected, sort_keys=True).encode()).hexdigest(),
    )


def mount_bench(app, tasks):
    busy = threading.Lock()

    def save(record):
        tasks.db.put("bench", record["id"], record)

    def detail(uid):
        return tasks.db.get("bench", checked(uid))

    def locate(uid, group, case):
        data = detail(uid)
        if data["status"] != "completed" or not 0 <= group < len(data["groups"]):
            raise HTTPException(404, "未找到该组")
        target = data["groups"][group]
        row = next((r for r in target["rows"] if r["id"] == case), None)
        if row is None:
            raise HTTPException(404, "找不到样本")
        return data, target, row

    @app.get("/api/bench")
    def listing():
        return {
            "axes": AXES,
            "reasons": list(REASONS),
            "cases": len(samples(RunConfig(split="all", limit=150))),
            "baseline": read_json(DATA / "results.json", {}).get("summary"),
            "runs": [
                {k: v for k, v in record.items() if k != "groups"}
                for record in tasks.db.all("bench")
            ],
        }

    @app.get("/api/bench/{uid}")
    def get(uid: str):
        return detail(uid)

    @app.post("/api/bench/authorization")
    def authorize(body: Request):
        if body.axis or not (body.config.provider == "live" or body.config.judge):
            raise HTTPException(422, "仅真实调用需要确认")
        selected = samples(body.config)
        permission = issue(tasks, tasks.settings(), body=scope(body, selected))
        permission["files"] = [{"path": c["id"], "type": "合成任务"} for c in selected]
        return permission

    @app.post("/api/bench")
    def start(body: Request):
        cfg = body.config
        selected = samples(cfg)
        if body.axis and body.axis not in AXES:
            raise HTTPException(422, "未登记的实验")
        paid = cfg.provider == "live" or cfg.judge
        settings = tasks.settings() if paid else None
        if paid:
            if body.axis:
                raise HTTPException(422, "消融只接受离线任务")
            consume(tasks, settings, body.authorization, body=scope(body, selected))
            if (
                not cfg.budget
                or not settings.input_price
                or not settings.output_price
                or (settings.budget and cfg.budget > settings.budget)
            ):
                raise HTTPException(422, "请检查单价和评测总预算")
            if cfg.provider == "live" and cfg.strategy == "offline":
                raise HTTPException(422, "请选择 ReAct 或 Plan")
            if cfg.judge and not settings.evaluation_model:
                raise HTTPException(422, "请配置评审模型")
        if body.source:
            _, group, _ = locate(body.source, body.group, cfg.case_id)
            if (
                cfg
                != RunConfig(**group["config"]).model_copy(
                    update={"case_id": cfg.case_id, "limit": 1}
                )
                or body.axis
            ):
                raise HTTPException(422, "回归应沿用原配置")
        if not busy.acquire(False):
            raise HTTPException(409, "有其他评测正在运行")
        uid = uuid4().hex
        record = {
            "id": uid,
            "created": now(),
            "status": "running",
            "config": cfg.model_dump(),
            "axis": body.axis,
            "done": 0,
            "total": len(selected) * len(AXES.get(body.axis, [None])),
            "source": body.source,
        }

        def progress(done, total):
            record.update(done=done, total=total)
            save(record)

        def worker():
            try:
                groups = benchmark_v3(
                    cfg,
                    axis=body.axis,
                    progress=progress,
                    settings=settings,
                    confirmed=paid,
                    cases=selected,
                )
                record.update(status="completed", groups=groups)
                if body.source:
                    with tasks.lock:
                        old, _, row = locate(body.source, body.group, cfg.case_id)
                        row["regression"] = {"run": uid, "passed": groups[0]["rows"][0]["passed"]}
                        save(old)
            except Exception as exc:
                record.update(
                    status="failed", error=type(exc).__name__ + "，请检查本地检索权重、配置及题集。"
                )
            finally:
                try:
                    save(record)
                finally:
                    busy.release()

        try:
            save(record)
            tasks.pool.submit(worker)
        except Exception:
            busy.release()
            raise
        return {"id": uid}

    @app.patch("/api/bench/{uid}/{group}/{case}")
    def annotate(uid: str, group: int, case: str, body: Annotation):
        with tasks.lock:
            data, target, row = locate(uid, group, case)
            if body.failure and body.failure not in REASONS:
                raise HTTPException(422, "未知分类")
            if body.supported is not None or body.hallucinated is not None:
                row["human"] = checked_labels(row, body.model_dump())
            row["mark"] = body.mark
            if body.failure:
                row["failure"] = body.failure
                row["suggestion"] = REASONS[body.failure]
            target["summary"] = metrics(target["rows"])
            save(data)
            return row
