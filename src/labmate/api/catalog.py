"""本地课程 YAML、受限文件副本及本次白名单上的检索接口。"""

import hashlib
import re
import time
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

import yaml
from fastapi import Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import Field

from ..course import Course, courses, safe_dir
from ..knowledge import ExtendedCatalog, Library
from ..materials import KINDS
from ..parsers import EXTRA, IMAGES, decode, guard_zip, picture
from .schemas import CourseKey, Job, Payload, Short
from .store import checked, ordinary

SHARED = {"课件": "knowledge", "教材": "knowledge", "历史报告": "history", "报告模板": "templates"}
CATEGORIES = {
    *SHARED,
    "个人规则",
    "实验指导书",
    "教师要求",
    "源代码",
    "工程文件",
    "截图",
    "录屏",
    "原始数据",
    "运行记录",
    "其他材料",
}
LIMIT = 64 * 1024**2


class CourseEdit(Payload):
    name: Short | None = None
    language: Short | None = None
    rules: list[Short] | None = None
    sections: list[Short] | None = Field(None, min_length=1, max_length=40)
    archived: bool | None = None
    default_template: str | None = None


class CreateCourse(CourseEdit):
    course_id: CourseKey
    name: Short


class Classification(Payload):
    category: Short
    job: Job | None = None
    course_id: CourseKey | None = None


class Index(Payload):
    course_id: CourseKey
    job: Job | None = None
    rebuild: bool = False
    demo: bool = False


class Search(Index):
    query: Short
    mode: Literal["bm25", "embedding", "hybrid"] = "bm25"
    top_k: int = Field(8, ge=1, le=30)
    authorization: str = ""


def folder(tasks, cid, job, category):
    tasks.course(cid)
    if category not in CATEGORIES:
        raise HTTPException(422, "不支持的分类")
    if category == "个人规则":
        return safe_dir(tasks.root, "private", "rules")
    if category in SHARED:
        return safe_dir(tasks.root, "courses", cid, SHARED[category])
    if not job or not re.fullmatch(r"\d{2,4}", job):
        raise HTTPException(422, "本次实验材料需要指定实验编号")
    return safe_dir(tasks.root, "courses", cid, "jobs", job)


def validate_file(name, raw):
    if not raw or len(raw) > LIMIT:
        raise HTTPException(413, "文件为空或超过 64 MiB")
    if (
        not name
        or len(name) > 135
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
        or name.startswith((".", "~$"))
        or name.rstrip(". ") != name
        or re.match(r"^(?:con|prn|aux|nul|com\d|lpt\d)\.", name, re.I)
    ):
        raise HTTPException(422, "文件名非法或包含路径")
    ext = Path(name).suffix.lower()
    if ext not in set.union(*KINDS.values(), EXTRA):
        raise HTTPException(415, "不支持该文件类型")
    if ext in KINDS["code"] | KINDS["text"] | {".yaml", ".yml", ".ioc", ".uvprojx", ".uvproj"}:
        if b"\0" in raw or raw.startswith(b"MZ"):
            raise HTTPException(415, "文件内容与文本类型不符")
        decode(raw)
    if ext in IMAGES:
        picture(raw)
    if ext in {".pptx", ".docx", ".xlsx"}:
        guard_zip(raw)
    if ext == ".pdf" and not raw.lstrip().startswith(b"%PDF"):
        raise HTTPException(415, "PDF 文件头无效")
    return ext


def path_for(tasks, item):
    name = item["stored"]
    if Path(name).name != name or name in {"..", "."}:
        raise ValueError("副本记录异常")
    return ordinary(folder(tasks, item["course_id"], item["job"], item["category"]) / name)


def copy_file(tasks, cid, job, category, name, raw):
    ext = validate_file(name, raw)
    dest = folder(tasks, cid, job, category)
    dest.mkdir(parents=True, exist_ok=True)
    shared = category in SHARED or category == "个人规则"
    scope = "个人" if category == "个人规则" else "课程" if shared else "实验"
    if category == "源代码" and ext not in KINDS["code"]:
        raise HTTPException(422, "请选择源代码文件")
    if category == "运行记录" and (
        ext in KINDS["code"] or re.search(r"历史|往届|history", name, re.I)
    ):
        raise HTTPException(422, "代码或历史报告不能作为实测记录")
    sha = hashlib.sha256(raw).hexdigest()
    for row in tasks.db.all("files"):
        if not row["removed"] and row["hash"] == sha and path_for(tasks, row).parent == dest:
            old = path_for(tasks, row)
            if old.exists() and hashlib.sha256(old.read_bytes()).hexdigest() == sha:
                return {**row, "duplicate": True}
    prefix = "" if shared or name.startswith(category) else category + "-"
    stored = prefix + name
    conflict = False
    if (dest / stored).exists():
        conflict = True
        stored = f"{Path(stored).stem} ({sha[:8]}){ext}"
    target = ordinary(dest / stored)
    if target.exists():
        raise HTTPException(409, "该文件版本已存在")
    if len(ExtendedCatalog(dest, cid).files) >= 120:
        raise HTTPException(409, "当前目录已达到 120 个文件上限")
    with target.open("xb") as output:
        output.write(raw)
    uid = uuid4().hex
    row = {
        "id": uid,
        "course_id": cid,
        "job": job,
        "category": category,
        "scope": scope,
        "name": name,
        "stored": stored,
        "size": len(raw),
        "hash": sha,
        "removed": False,
        "renamed": conflict,
    }
    return tasks.db.put("files", uid, row)


def deactivate(tasks, row):
    """只将本系统创建且哈希仍相符的副本移入隐藏保留区，原件不动。"""
    path = path_for(tasks, row)
    if hashlib.sha256(path.read_bytes()).hexdigest() != row["hash"]:
        raise HTTPException(409, "副本已在外部更改，保留文件并停止操作")
    archive = safe_dir(tasks.root, "private", "retired")
    archive.mkdir(parents=True, exist_ok=True)
    dest = ordinary(archive / (checked(row["id"]) + ".bin"))
    if dest.exists() or not path.resolve().is_relative_to(tasks.root):
        raise HTTPException(409, "副本路径冲突")
    path.rename(dest)
    tasks.db.put("files", row["id"], {**row, "removed": True})


def library(tasks, cid, job=None, demo=False, rebuild=False, chunking="structure"):
    course = tasks.course(cid)
    if not demo:
        base = safe_dir(tasks.root, "courses", cid, *(("jobs", job) if job else ()))
        base.mkdir(parents=True, exist_ok=True)
    if not job:
        course = course.model_copy(update={"default_template": ""})
    return Library(
        tasks.root,
        course,
        job,
        demo,
        secret=tasks.settings().api_key.get_secret_value(),
        rebuild=rebuild,
        chunking=chunking,
    )


def documents(tasks, lib):
    index = {
        path_for(tasks, r): r
        for r in tasks.db.all("files")
        if not r["removed"] and (r["course_id"] == lib.course.course_id or r["scope"] == "个人")
    }
    items = []
    for d in lib.listing():
        cat, info = lib.sources[d["document_id"]]
        row = index.get(cat.roots["task"] / info.file_name, {})
        items.append(
            {
                **d,
                "size": info.size,
                "upload": row.get("id"),
                "category": row.get("category"),
                "scope": row.get("scope"),
                "original_name": row.get("name", info.file_name),
            }
        )
    return items


def mount_catalog(app, tasks):
    def save(c):
        dest = safe_dir(tasks.root, "private", "configs")
        dest.mkdir(parents=True, exist_ok=True)
        tmp = dest / (uuid4().hex + ".tmp")
        with tmp.open("x", encoding="utf8") as f:
            yaml.safe_dump(c.model_dump(), f, allow_unicode=True, sort_keys=False)
        tmp.replace(ordinary(dest / (c.course_id + ".yaml")))
        return c

    @app.post("/api/courses")
    def create(body: CreateCourse):
        with tasks.lock:
            if body.course_id in courses(tasks.root):
                raise HTTPException(409, "课程编号已存在")
            data = {
                "language": "通用",
                "sections": ["实验目的", "实验步骤", "实验结果", "实验总结"],
                "rules": [],
                "forbidden": ["不得虚构实测"],
                "aliases": [],
                "analysis": "对照教师要求核查证据",
                "required": ["source_code", "experiment_result"],
            }
            return save(Course.model_validate({**data, **body.model_dump(exclude_none=True)}))

    @app.get("/api/courses/{cid}")
    def get_course(cid: CourseKey):
        return tasks.course(cid)

    @app.patch("/api/courses/{cid}")
    def edit(cid: CourseKey, body: CourseEdit):
        with tasks.lock:
            return save(
                Course.model_validate(
                    {**tasks.course(cid).model_dump(), **body.model_dump(exclude_none=True)}
                )
            )

    @app.post("/api/materials/upload")
    def upload(
        file: UploadFile,
        course_id: Annotated[CourseKey, Form()],
        category: Annotated[str, Form()],
        job: Annotated[Job | None, Form()] = None,
    ):
        raw = file.file.read(LIMIT + 1)
        with tasks.lock:
            try:
                return copy_file(tasks, course_id, job, category, file.filename, raw)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(422, "文件无效，请检查名称、格式和内容") from None

    def current(uid):
        row = tasks.db.get("files", checked(uid))
        if row["removed"]:
            raise HTTPException(404, "材料已移除")
        return row

    @app.patch("/api/materials/{uid}")
    def change(uid: str, body: Classification):
        with tasks.lock:
            row = current(uid)
            path = path_for(tasks, row)
            cid = body.course_id or row["course_id"]
            job = body.job or row["job"]
            if (
                folder(tasks, cid, job, body.category) == path.parent
                and body.category == row["category"]
            ):
                return row
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != row["hash"]:
                raise HTTPException(409, "副本已更改")
            if folder(tasks, cid, job, body.category) == path.parent:
                if row["scope"] == "课程":
                    return tasks.db.put("files", uid, {**row, "category": body.category})
                validate_file(row["name"], raw)
                if body.category == "运行记录" and (
                    path.suffix.lower() in KINDS["code"]
                    or re.search(r"历史|往届|history", row["name"], re.I)
                ):
                    raise HTTPException(422, "代码或历史报告不能作为实测记录")
                if body.category == "源代码" and path.suffix.lower() not in KINDS["code"]:
                    raise HTTPException(422, "请选择源代码文件")
                renamed = ordinary(path.parent / (body.category + "-" + row["name"]))
                if renamed.exists():
                    raise HTTPException(409, "目标分类存在同名文件")
                path.rename(renamed)
                return tasks.db.put(
                    "files", uid, {**row, "stored": renamed.name, "category": body.category}
                )
            new = copy_file(tasks, cid, job, body.category, row["name"], raw)
            deactivate(tasks, row)
            return new

    @app.delete("/api/materials/{uid}")
    def remove(uid: str):
        with tasks.lock:
            row = current(uid)
            deactivate(tasks, row)
            return {"removed": uid}

    @app.get("/api/materials")
    @app.get("/api/knowledge/documents")
    def listing(course_id: CourseKey, job: Job | None = None, demo: bool = False):
        return documents(tasks, library(tasks, course_id, job, demo))

    @app.get("/api/materials/{docid}")
    def preview(docid: str, course_id: CourseKey, job: Job | None = None, demo: bool = False):
        lib = library(tasks, course_id, job, demo)
        if docid not in lib.docs:
            raise HTTPException(404, "材料不属于本次范围")
        return lib.docs[docid]

    @app.get("/api/materials/{docid}/image")
    def image(
        docid: str,
        course_id: CourseKey,
        job: Job | None = None,
        demo: bool = False,
        asset: int = 0,
        version: str = "",
    ):
        lib = library(tasks, course_id, job, demo)
        if (
            docid not in lib.docs
            or not 0 <= asset < 12
            or (version and version != lib.docs[docid].file_hash)
        ):
            raise HTTPException(404, "找不到图片")
        try:
            return Response(lib.image(docid, asset)[2], media_type="image/jpeg")
        except Exception:
            raise HTTPException(404, "无法提取该图像") from None

    @app.post("/api/knowledge/index")
    def index(body: Index):
        lib = library(tasks, body.course_id, body.job, body.demo, body.rebuild)
        return {"changed": lib.changed, "cached": lib.cache_hits, "parts": len(lib.parts)}

    @app.get("/api/knowledge/chunks/{key}")
    def chunk(key: str, course_id: CourseKey, job: Job | None = None):
        entry = library(tasks, course_id, job).parts.get(key)
        if not entry:
            raise HTTPException(404, "本次范围内没有该片段")
        return entry

    @app.post("/api/knowledge/search")
    def search(body: Search):
        start = time.perf_counter()
        lib = library(tasks, body.course_id, body.job, body.demo)
        if body.mode != "bm25":
            from ..providers.multimodal import MultiProvider
            from .options import consume

            cfg = tasks.settings()
            consume(tasks, cfg, body.authorization, lib, body=body)
            lib.embedder = MultiProvider(cfg, confirmed=True)
        hits = lib.search(body.query, body.top_k, mode=body.mode)
        return {
            "mode": lib.mode,
            "warning": lib.warning,
            "ms": round((time.perf_counter() - start) * 1000, 2),
            "items": [{**e.model_dump(), "score": lib.scores[e.evidence_id]} for e in hits],
        }
