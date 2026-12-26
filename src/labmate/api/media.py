"""工作台本地媒体分析。客户端仅提交课程、实验及已登记文档的编号。"""

import base64
import io
from contextlib import contextmanager
from typing import Literal

from fastapi import HTTPException, Query
from fastapi.responses import Response
from PIL import Image
from pydantic import Field

from ..media.ocr import authorized_bytes, cache_ocr, extract, pdf_image
from ..media.project import inspect_project
from ..media.video import sample_video
from .catalog import library
from .schemas import CourseKey, Job, Payload, Short


class Selection(Payload):
    course_id: CourseKey
    job: Job | None = None
    document_id: Short
    version: Short
    demo: bool = False


class OCRRequest(Selection):
    asset: int = Field(0, ge=0, le=11)
    page: int | None = Field(None, ge=1, le=10000)


class Sampling(Selection):
    interval: float = Field(0.5, ge=0.05, le=60)
    mode: Literal["interval", "scene", "hybrid"] = "hybrid"


def check(lib, key, version):
    if key not in lib.docs:
        raise HTTPException(404, "材料不在当前范围内")
    if version != lib.docs[key].file_hash:
        raise HTTPException(409, "材料已变更，请刷新后重选")
    return lib.docs[key]


@contextmanager
def guarded(message):
    """解码器的异常可能包含原始内容，不直接发送给客户端。"""
    try:
        yield
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, message) from None


def thumbnail(raw):
    with Image.open(io.BytesIO(raw)) as image, io.BytesIO() as buf:
        image.thumbnail((320, 180))
        image.save(buf, "JPEG")
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def mount_media(app, tasks):
    @app.get("/api/media/{docid}/page")
    def render(
        docid: Short,
        course_id: CourseKey,
        version: Short,
        page: int = Query(ge=1, le=10000),
        job: Job | None = None,
        demo: bool = False,
    ):
        lib = library(tasks, course_id, job, demo)
        check(lib, docid, version)
        with guarded("请检查 PDF 和页码是否正确"):
            return Response(pdf_image(lib, docid, page), media_type="image/png")

    @app.post("/api/media/ocr")
    def recognize(body: OCRRequest):
        lib = library(tasks, body.course_id, body.job, body.demo)
        doc = check(lib, body.document_id, body.version)
        if (doc.file_type == ".pdf") != (body.page is not None) or (body.page and body.asset):
            raise HTTPException(422, "PDF 请选择页码，其他材料请选择图片")
        with guarded("无法识别，请核对图片、页码与本地 OCR 依赖"):
            result = extract(
                lib,
                body.document_id,
                body.asset,
                body.page,
                secret=tasks.settings().api_key.get_secret_value(),
            )
            cache_ocr(lib, result)
            return result

    @app.post("/api/media/video")
    def video(body: Sampling):
        lib = library(tasks, body.course_id, body.job, body.demo)
        doc = check(lib, body.document_id, body.version)
        with guarded("无法解码视频，请检查格式和尺寸"):
            raw = authorized_bytes(lib, body.document_id)
            report, images = sample_video(raw, doc.file_type, body.interval, body.mode)
            for frame, image in zip(report["frames"], images, strict=True):
                frame["thumbnail"] = thumbnail(image)
            return report

    @app.get("/api/media/project")
    def project(course_id: CourseKey, job: Job, demo: bool = False):
        lib = library(tasks, course_id, job, demo)
        requirements = [
            line[:160]
            for part in lib.parts.values()
            if part.source_type in {"teacher_requirement", "experiment_guide"}
            and part.extraction_method != "metadata"
            and not part.metadata.get("needs_review")
            for line in part.content.splitlines()
            if line.strip()
        ][:80]
        return inspect_project(lib, requirements)
