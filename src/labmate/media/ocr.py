"""单页、单帧离线 OCR。内容按文件版本隔离，坐标基于实际识别输入。"""

import hashlib
import io
import json
import re
import sqlite3
import threading
from contextlib import closing
from functools import lru_cache
from typing import Protocol

from PIL import Image

from ..domain import Part
from ..materials import is_link
from ..registry import ToolError

_pdf_lock = threading.Lock()
_ocr_lock = threading.Lock()
VERSION = "rapidocr-ppocrv4-1"


class OCRProvider(Protocol):
    name: str

    def read(self, raw: bytes) -> list: ...


@lru_cache(maxsize=1)
def _load():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1, text_score=0.15)


class LocalOCR:
    name = VERSION

    def read(self, raw: bytes) -> list:
        with _ocr_lock:
            try:
                found, _ = _load()(raw)
            except ImportError as exc:
                raise ToolError("ocr_not_installed") from exc
        return found or []


def authorized_bytes(lib, docid: str) -> bytes:
    if docid not in lib.sources:
        raise ToolError("unknown_document")
    cat, item = lib.sources[docid]
    raw = cat._read(item)
    if hashlib.sha256(raw).hexdigest() != lib.docs[docid].file_hash:
        raise ToolError("material_changed")
    return raw


def pdf_image(lib, docid: str, page_number: int) -> bytes:
    """PDFium 不支持并发调用，限制像素并在锁内关闭所有原生对象。"""
    import pypdfium2 as pdfium

    if docid not in lib.docs or lib.docs[docid].file_type != ".pdf":
        raise ToolError("not_pdf")
    raw = authorized_bytes(lib, docid)
    with _pdf_lock, closing(pdfium.PdfDocument(raw)) as pdf:
        if not 1 <= page_number <= len(pdf):
            raise ToolError("invalid_page")
        page = pdf[page_number - 1]
        width, height = page.get_size()
        if not 0 < min(width, height) <= max(width, height) < 100_000:
            raise ToolError("invalid_page_size")
        scale = min(2.6, 2000 / max(width, height))
        with closing(page.render(scale=scale)) as bitmap, io.BytesIO() as buf:
            bitmap.to_pil().save(buf, format="PNG")
            return buf.getvalue()


def analyze(raw: bytes, provider: OCRProvider | None = None):
    provider = provider or LocalOCR()
    with Image.open(io.BytesIO(raw)) as im:
        width, height = im.size
        if min(width, height) < 8 or max(width, height) > 2500:
            raise ToolError("invalid_ocr_size")
    rows = provider.read(raw)
    boxes = []
    for polygon, text, score in rows[:200]:
        if not text or not 0 <= float(score) <= 1 or len(polygon) != 4:
            continue
        points = [[max(0, min(width, round(x))), max(0, min(height, round(y)))] for x, y in polygon]
        numeric = bool(re.search(r"\d|Hz|ms|mV|采样|频率|波特率", text, re.I))
        review = float(score) < (0.93 if numeric else 0.80)
        boxes.append(
            {
                "raw_text": str(text)[:1200],
                "confidence": round(float(score), 5),
                "polygon": points,
                "needs_review": review,
                "numeric": numeric,
            }
        )
    return {
        "engine": provider.name,
        "width": width,
        "height": height,
        "regions": boxes,
        "truncated": len(rows) > 200,
    }


def extract(lib, docid, asset=0, page=None, *, secret="", provider=None):
    """先完成授权读取，再运行识别。返回的内容可经缓存映射为独立证据。"""
    from ..knowledge import protect

    if docid not in lib.docs:
        raise ToolError("unknown_document")
    doc = lib.docs[docid]
    if page is not None:
        raw = pdf_image(lib, docid, page)
        name = f"第{page}页"
        source = {"page_number": page}
    else:
        if not 0 <= asset < 12:
            raise ToolError("unknown_asset")
        name, meta, raw = lib.image(docid, asset)
        source = {"asset_index": asset}
        for key in ("slide_number", "time_s", "anchors"):
            if key in meta:
                source[key] = meta[key]
    result = analyze(raw, provider)
    result.update({"source": name, "file_hash": doc.file_hash, "document_id": docid, **source})
    # 复用索引中的凭据过滤器，缓存及 UI 均只保留脱敏文本。
    shadow = doc.model_copy(update={"metadata": result, "content": []})
    return protect(shadow, secret).metadata


def regions_to_parts(result):
    common = {k: v for k, v in result.items() if k not in {"regions", "document_id", "file_hash"}}
    for n, box in enumerate(result["regions"], 1):
        flag = "待确认 " if box["needs_review"] else ""
        yield Part(
            location=f"{result['source']} · OCR 区域{n}",
            page_number=result.get("page_number"),
            slide_number=result.get("slide_number"),
            content=flag + box["raw_text"],
            metadata={**common, **box, "ocr": True, "region": n},
        )


def cache_ocr(lib, result):
    path = lib.db
    if is_link(path) or is_link(path.parent) or path.stat().st_nlink != 1:
        raise ToolError("invalid_index")
    key = result["document_id"]
    if key not in lib.docs or lib.docs[key].file_hash != result["file_hash"]:
        raise ToolError("material_changed")
    if not result["regions"]:
        return
    with closing(sqlite3.connect(path, timeout=15)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ocr (doc TEXT, hash TEXT, spot TEXT, data TEXT, PRIMARY KEY(doc,hash,spot))"
        )
        conn.execute(
            "INSERT OR REPLACE INTO ocr VALUES(?,?,?,?)",
            (key, result["file_hash"], result["source"], json.dumps(result, ensure_ascii=False)),
        )


def attach_ocr(conn, doc, secret):
    """仅索引已经主动识别的材料。旧哈希结果不随同名替换而迁移。"""
    from ..knowledge import protect

    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr'").fetchone():
        return
    for (data,) in conn.execute(
        "SELECT data FROM ocr WHERE doc=? AND hash=? ORDER BY rowid",
        (doc.document_id, doc.file_hash),
    ):
        result = json.loads(data)
        if result["engine"] != VERSION:
            continue
        parts = list(regions_to_parts(result))
        safe = protect(doc.model_copy(update={"content": parts, "metadata": {}}), secret)
        available = max(0, 400 - len(doc.content))
        doc.content.extend(safe.content[:available])
        if available < len(parts):
            doc.parse_status = "partial"
            doc.metadata["warning"] = "OCR 片段达到索引上限，仍可单页查看原识别结果。"
            break
