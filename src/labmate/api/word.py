"""按任务生成 DOCX 副本。浏览器只传目录编号、证据编号及待编辑区块。"""

from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import Response

from ..journal import directory, restore, snapshot_lock
from ..word import WordOptions, available_images, prepare, render_report
from ..word.template import digest
from .catalog import library
from .store import checked, ordinary
from .tasks import clean_input, now

MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def mount_word(app, tasks):
    def current(uid):
        row = tasks.db.get("tasks", checked(uid))
        if row["status"] == "running":
            raise HTTPException(409, "请等待任务本轮结束")
        path = directory(tasks.root, uid)
        if not ordinary(path / "state.json").is_file():
            raise HTTPException(409, "请先运行并保存实验任务")
        with snapshot_lock(uid):
            state = restore(tasks.root, uid)
        if (state.course_id, state.experiment_id, state.demo) != (
            row["course_id"],
            row["job"],
            row["demo"],
        ):
            raise HTTPException(409, "任务与材料目录不匹配")
        return state, library(tasks, row["course_id"], row["job"], row["demo"])

    def version(uid, vid):
        tasks.db.get("tasks", checked(uid))
        return tasks.db.get("word-" + uid, checked(vid))

    @app.get("/api/tasks/{uid}/word")
    def preview(uid: str, document_id: str = ""):
        s, lib = current(uid)
        files = [
            {
                "id": d.document_id,
                "name": d.file_name,
                "mode": "template" if d.source_type == "template" else "style",
            }
            for d in lib.docs.values()
            if d.source_type in ("template", "historical_report") and d.file_type == ".docx"
        ]
        selected = next((f for f in files if f["id"] == document_id), None)
        if document_id and not selected:
            raise HTTPException(404, "此材料不可用于本任务")
        opt = WordOptions(mode=selected["mode"] if selected else "free", document_id=document_id)
        _, slots, style, sections, mapping, hash_value = prepare(s, lib, opt)
        versions = [
            {k: r[k] for k in ("id", "created", "revision", "changed", "mode", "base_version")}
            for r in tasks.db.all("word-" + uid)
        ]
        return {
            "course_id": s.course_id,
            "job": s.experiment_id,
            "demo": s.demo,
            "revision": s.revision,
            "ready": bool(s.draft and s.cited),
            "files": files,
            "slots": [x.info() for x in slots],
            "style": style,
            "sections": sections,
            "mapping": mapping,
            "versions": versions,
            "hash": hash_value,
            "images": [
                {
                    "id": key,
                    "file": e.file_path,
                    "location": e.location,
                    "src": f"/api/materials/{e.document_id}/image?course_id={s.course_id}&job={s.experiment_id}&demo={str(s.demo).lower()}&asset={e.metadata['asset']}&version={e.file_hash}",
                }
                for key, e in available_images(s).items()
            ],
        }

    @app.post("/api/tasks/{uid}/word")
    def generate(uid: str, body: WordOptions, revision: int, template_hash: str = ""):
        s, lib = current(uid)
        if s.revision != revision:
            raise HTTPException(409, "任务已有新版本，请刷新后核对")
        prior = version(uid, body.base_version) if body.base_version else None
        if body.note:
            body = body.model_copy(update={"note": clean_input(body.note, tasks.settings())})
        try:
            data, quality = render_report(s, lib, body, previous=prior)
        except (ValueError, HTTPException):
            raise
        except Exception:
            raise HTTPException(422, "生成失败，请检查模板结构和图片格式") from None
        if not prior and quality["template_hash"] != template_hash:
            raise HTTPException(409, "模板发生变化，请刷新后核对")
        key = uuid4().hex
        result = {
            **quality,
            "created": now(),
            "id": key,
            "mode": quality["layout"]["mode"],
            "base_version": body.base_version,
        }
        with tasks.lock:
            row = tasks.db.get("tasks", uid)
            if (
                uid in tasks.active
                or restore(tasks.root, uid).revision != revision
                or row["archived"]
            ):
                raise HTTPException(409, "任务状态已变化，请刷新后重试")
            path = ordinary(directory(tasks.root, uid) / f"word-{key}.docx")
            with path.open("xb") as f:
                f.write(data)
            return tasks.db.put("word-" + uid, key, result)

    @app.get("/api/tasks/{uid}/word/{vid}")
    def details(uid: str, vid: str):
        return version(uid, vid)

    @app.get("/api/tasks/{uid}/word/{vid}/download")
    def download(uid: str, vid: str):
        entry = version(uid, vid)
        path = ordinary(directory(tasks.root, uid) / f"word-{vid}.docx")
        if not path.exists():
            raise HTTPException(404, "本地副本不存在")
        raw = path.read_bytes()
        if digest(raw) != entry["sha256"]:
            raise HTTPException(409, "副本在工作台外发生了变化")
        return Response(
            raw,
            media_type=MIME,
            headers={"Content-Disposition": f'attachment; filename="LabMate-{vid[:8]}.docx"'},
        )
