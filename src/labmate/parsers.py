"""只处理内存字节。片段保留原始位置，多媒体帧仅在请求时重新提取。"""

import csv
import io
import json
import math
import re
import zipfile
from collections.abc import Callable, Iterator
from itertools import islice
from pathlib import Path
from statistics import fmean

import yaml
from PIL import Image

from .domain import Document, Part
from .materials import KINDS, _chunks, _document, _lines

PARSERS: dict[str, Callable[[bytes, Document], Iterator[Part]]] = {}
IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
CONTAINERS = {".zip", ".rar", ".7z", ".uvprojx", ".uvproj", ".ioc", ".mp4", ".mov", ".avi", ".mkv"}
EXTRA = IMAGES | CONTAINERS | {".xls", ".xlsx", ".yaml", ".yml"}


def parser(*exts):
    def register(fn):
        for ext in exts:
            if ext in PARSERS:
                raise ValueError("解析器重复")
            PARSERS[ext] = fn
        return fn

    return register


def decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030")


@parser(*((KINDS["text"] - {".json", ".csv", ".tsv"}) | KINDS["code"]))
def text_parts(raw, doc):
    if doc.file_type not in KINDS["code"]:
        for loc, text in _lines(raw):
            nums = re.findall(r"L(\d+)", loc)
            yield Part(location=loc, content=text, line_range=(int(nums[0]), int(nums[-1])))
        return
    lines = decode(raw).splitlines()
    start = 0
    # 优先在函数定义处断开，同时限制超长函数的片段大小。
    for i, line in enumerate(lines):
        if i > start and (
            re.match(r"^(?:def |function |(?:static\s+)?[\w*]+\s+\w+\s*\()", line)
            or i - start >= 60
            or sum(map(len, lines[start:i])) > 1400
        ):
            yield from code_block(lines, start, i)
            start = i
    yield from code_block(lines, start, len(lines))


def code_block(lines, start, end):
    for loc, text in _chunks(f"L{start + 1}-L{end}", "\n".join(lines[start:end])):
        yield Part(location=loc, content=text, line_range=(start + 1, end))


@parser(".yaml", ".yml", ".json")
def structured(raw, doc):
    text = decode(raw)
    if doc.file_type == ".json":
        value = json.loads(text)
    else:
        if len(raw) > 1024 * 1024 or any(
            isinstance(t, yaml.tokens.AliasToken) for t in yaml.scan(text)
        ):
            raise ValueError("YAML 文件过大或含别名")
        value = yaml.safe_load(text)
    doc.metadata["root_type"] = type(value).__name__
    doc.metadata["keys"] = [str(k) for k in list(value)[:60]] if isinstance(value, dict) else []
    yield from text_parts(raw, doc)


def guard_zip(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if (
            len(archive.filelist) > 3000
            or sum(i.file_size for i in archive.filelist) > 48 * 1024**2
        ):
            raise ValueError("容器超过安全限制")


def tables(raw, ext):
    if ext in {".csv", ".tsv"}:
        yield "数据", csv.reader(io.StringIO(decode(raw)), delimiter="," if ext == ".csv" else "\t")
    elif ext == ".xlsx":
        from openpyxl import load_workbook

        guard_zip(raw)
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book:
                yield sheet.title, sheet.iter_rows(values_only=True)
        finally:
            book.close()
    else:
        import xlrd

        book = xlrd.open_workbook(file_contents=raw, on_demand=True)
        try:
            for sheet in book.sheets():
                yield sheet.name, (sheet.row_values(i) for i in range(sheet.nrows))
        finally:
            book.release_resources()


@parser(".csv", ".tsv", ".xlsx", ".xls")
def sheets(raw, doc):
    doc.metadata["sheets"] = []
    for sheet, iterator in islice(tables(raw, doc.file_type), 33):
        if len(doc.metadata["sheets"]) >= 32:
            doc.parse_status = "partial"
            break
        iterator = iter(iterator)
        keys = [str(x)[:100] for x in next(iterator, ())]
        if len(keys) > 128:
            doc.parse_status = "partial"
        keys = keys[:128]
        columns = [[] for _ in keys]
        rows = 0
        sample = []
        for row in iterator:
            if rows >= min(100000, 600000 // max(1, len(keys))):
                doc.parse_status = "partial"
                break
            rows += 1
            if rows <= 4:
                sample.append([str(v)[:80] for v in row[: len(keys)]])
            for column, v in zip(columns, row, strict=False):
                try:
                    val = float(v)
                    if math.isfinite(val):
                        column.append(val)
                except (TypeError, ValueError, OverflowError):
                    continue
        summary = {
            "sheet": sheet,
            "headers": keys,
            "rows": rows,
            "columns": len(keys),
            "numeric": [
                {"column": k, "count": len(v), "min": min(v), "max": max(v), "mean": fmean(v)}
                for k, v in zip(keys, columns, strict=True)
                if v
            ],
        }
        doc.metadata["sheets"].append(summary)
        for loc, text in _chunks(
            f"表 {sheet}", json.dumps({**summary, "sample": sample}, ensure_ascii=False)
        ):
            yield Part(location=loc, content=text)


def picture(raw: bytes) -> tuple[dict, bytes]:
    with Image.open(io.BytesIO(raw)) as im:
        if im.width * im.height > 20_000_000 or im.format not in {"PNG", "JPEG", "WEBP", "BMP"}:
            raise ValueError("图像格式或尺寸超限")
        meta = {"width": im.width, "height": im.height, "format": im.format}
        im.thumbnail((1280, 1280))
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="JPEG", quality=88)
        return meta, buf.getvalue()


def assets(raw: bytes, ext: str):
    """图像按需取用。仅解码容器中的视频流，不打开外部地址。"""
    if ext in IMAGES:
        yield "原图", *picture(raw)
    if ext in {".docx", ".pptx"}:
        guard_zip(raw)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for name in z.namelist():
                if (
                    name.startswith(("word/media/", "ppt/media/"))
                    and Path(name).suffix.lower() in IMAGES
                ):
                    yield name, *picture(z.read(name))
    if ext in {".mp4", ".mov"}:
        import av

        with av.open(
            io.BytesIO(raw), format="mov", options={"enable_drefs": "0", "use_absolute_path": "0"}
        ) as movie:
            stream = movie.streams.video[0]
            if stream.width * stream.height > 10_000_000:
                raise ValueError("视频尺寸超限")
            stream.codec_context.skip_frame = "NONKEY"
            for i, frame in enumerate(islice(movie.decode(stream), 8)):
                buf = io.BytesIO()
                frame.to_image().save(buf, format="PNG")
                yield f"关键帧{i + 1} · {float(frame.time or 0):.3f}s", *picture(buf.getvalue())


@parser(*IMAGES, ".mp4", ".mov", ".docx", ".pptx", ".pdf")
def media(raw, doc):
    ext = doc.file_type
    if ext == ".docx":
        from docx import Document as Word

        guard_zip(raw)
        word = Word(io.BytesIO(raw))
        heading = ""
        for i, p in enumerate(word.paragraphs, 1):
            style = p.style.name if p.style else ""
            if style.startswith(("Heading", "标题", "Title")):
                heading = p.text[:160]
            for loc, text in _chunks(f"段落{i}", p.text):
                yield Part(
                    location=loc, content=text, metadata={"heading": heading, "style": style}
                )
        for i, table in enumerate(word.tables, 1):
            for j, row in enumerate(table.rows, 1):
                for loc, text in _chunks(f"表{i}行{j}", " | ".join(c.text for c in row.cells)):
                    yield Part(location=loc, content=text)
    if ext in {".pdf", ".pptx"}:
        if ext == ".pptx":
            guard_zip(raw)
        pages = set()
        for loc, text in _document(raw, ext):
            n = int(re.search(r"\d+", loc)[0])
            pages.add(n)
            for pos, chunk in _chunks(loc, text):
                yield Part(
                    location=pos,
                    content=chunk,
                    page_number=n if ext == ".pdf" else None,
                    slide_number=n if ext == ".pptx" else None,
                )
        if ext == ".pdf":
            from pypdf import PdfReader

            if len(pages) < len(PdfReader(io.BytesIO(raw)).pages):
                doc.parse_status = "partial"
                doc.metadata["warning"] = "部分页面无可提取文字，未执行 OCR"
    for i, (name, meta, _) in enumerate(islice(assets(raw, ext), 12)):
        doc.parse_status = "partial"
        doc.metadata.setdefault("assets", []).append({"name": name, **meta})
        yield Part(
            location=name,
            content=f"仅图像元数据 {meta}，未分析画面。",
            metadata={"asset": i, **meta},
        )


def parse(doc: Document, raw: bytes) -> Document:
    fn = PARSERS.get(doc.file_type)
    if not fn:
        doc.parse_status = "unsupported"
        doc.metadata["reason"] = "仅登记文件，未解析工程配置或解压"
        return doc
    try:
        for part in fn(raw, doc):
            if len(doc.content) >= 400:
                doc.parse_status = "partial"
                break
            doc.content.append(part)
        if not doc.content:
            doc.parse_status = "partial"
    except Exception as exc:
        doc.parse_status = "partial" if doc.content else "error"
        doc.metadata["error"] = type(exc).__name__
    return doc
