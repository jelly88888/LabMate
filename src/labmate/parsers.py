"""只处理内存字节。片段保留原始位置，多媒体帧仅在请求时重新提取。"""

import csv
import io
import json
import math
import re
import zipfile
from collections import defaultdict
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
    from .media.project import C_FN, MAT

    lines = decode(raw).splitlines()
    pattern = {
        ".m": MAT,
        ".py": re.compile(r"^\s*(?:async\s+)?def\s+(\w+)"),
    }.get(doc.file_type, C_FN)
    start = 0
    function = ""
    # 优先在函数定义处断开，同时限制超长函数的片段大小。
    for i, line in enumerate(lines):
        signature = pattern.match(
            line if doc.file_type in {".m", ".py"} else "\n".join(lines[i : i + 3])[:1200]
        )
        if signature:
            boundary = i
            # MATLAB 的函数说明常放在定义之前，保留紧邻的注释。
            if doc.file_type == ".m":
                while boundary > start and lines[boundary - 1].lstrip().startswith("%"):
                    boundary -= 1
            if boundary > start:
                yield from code_block(lines, start, boundary, function)
                start = boundary
            function = signature[1]
        elif i - start >= 60 or sum(map(len, lines[start:i])) > 1400:
            yield from code_block(lines, start, i, function)
            start = i
    yield from code_block(lines, start, len(lines), function)


def code_block(lines, start, end, function):
    for loc, text in _chunks(f"L{start + 1}-L{end}", "\n".join(lines[start:end])):
        yield Part(
            location=loc, content=text, line_range=(start + 1, end), metadata={"function": function}
        )


@parser(".uvproj", ".uvprojx", ".ioc")
def project_config(raw, doc):
    from .media.project import config_parts

    yield from config_parts(raw, doc)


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


def _anchors(raw, ext):
    """按内嵌对象关系定位图片。只读取打包的部件，不请求外链。"""
    from docx.oxml.ns import qn

    found = defaultdict(list)

    def locate(node, part, location, slide=None):
        for blip in node.xpath(".//a:blip"):
            rid = blip.get(qn("r:embed"))
            if not rid or rid not in part.rels or part.rels[rid].is_external:
                continue
            key = str(part.rels[rid].target_part.partname).lstrip("/")
            found[key].append({"location": location, "slide_number": slide})

    if ext == ".docx":
        from docx import Document as Word

        word = Word(io.BytesIO(raw))
        for i, p in enumerate(word.paragraphs, 1):
            locate(p._p, word.part, f"段落{i}")
        for i, table in enumerate(word.tables, 1):
            for j, row in enumerate(table.rows, 1):
                locate(row._tr, word.part, f"表{i}行{j}")
    else:
        from pptx import Presentation

        for i, slide in enumerate(Presentation(io.BytesIO(raw)).slides, 1):
            for j, shape in enumerate(slide.shapes, 1):
                locate(shape._element, slide.part, f"幻灯片{i}形状{j}", i)
    return found


def assets(raw: bytes, ext: str):
    """图像按需取用。仅解码容器中的视频流，不打开外部地址。"""
    if ext in IMAGES:
        yield "原图", *picture(raw)
    if ext in {".docx", ".pptx"}:
        guard_zip(raw)
        anchors = _anchors(raw, ext)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for name in z.namelist():
                if (
                    name.startswith(("word/media/", "ppt/media/"))
                    and Path(name).suffix.lower() in IMAGES
                ):
                    meta, data = picture(z.read(name))
                    if anchors[name]:
                        meta.update(
                            anchors=anchors[name][:40],
                            slide_number=anchors[name][0]["slide_number"],
                        )
                    yield name, meta, data
    if ext in {".mp4", ".mov", ".avi", ".mkv"}:
        from .media.video import video_assets

        yield from video_assets(raw, ext)


def word_text(p):
    """OMML 作为文本线索保留，复杂分式和上下标需回看原文。"""
    formulas = ["".join(node.itertext()) for node in p._p.xpath(".//m:oMath")]
    return p.text + "".join(f" [公式原文片段 {f}]" for f in formulas)


@parser(*IMAGES, ".mp4", ".mov", ".avi", ".mkv", ".docx", ".pptx", ".pdf")
def media(raw, doc):
    ext = doc.file_type
    if ext == ".docx":
        from docx import Document as Word

        guard_zip(raw)
        word = Word(io.BytesIO(raw))
        from docx.table import Table

        headings = {}
        i = table_number = 0
        for p in word.iter_inner_content():
            if isinstance(p, Table):
                table_number += 1
                for j, row in enumerate(p.rows, 1):
                    cells = [" ".join(word_text(x) for x in c.paragraphs) for c in row.cells]
                    for loc, text in _chunks(f"表{table_number}行{j}", " | ".join(cells)):
                        yield Part(
                            location=loc,
                            content=text,
                            metadata={
                                "headings": list(headings.values()),
                                "table": table_number,
                                "row": j,
                            },
                        )
                continue
            i += 1
            style = p.style.name if p.style else ""
            if style.startswith(("Heading", "标题", "Title")):
                level = int((re.findall(r"\d+", style) or [0])[0])
                headings = {k: v for k, v in headings.items() if k < level}
                headings[level] = p.text[:160]
            for loc, text in _chunks(f"段落{i}", word_text(p)):
                yield Part(
                    location=loc,
                    content=text,
                    metadata={
                        "heading": next(reversed(headings.values()), ""),
                        "headings": list(headings.values()),
                        "style": style,
                    },
                )
    if ext in {".pdf", ".pptx"}:
        if ext == ".pptx":
            guard_zip(raw)
        pages = set()
        for loc, text in _document(raw, ext):
            n = int(re.search(r"\d+", loc)[0])
            if text.strip():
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

            doc.metadata["pages"] = len(PdfReader(io.BytesIO(raw)).pages)
            if len(pages) < doc.metadata["pages"]:
                doc.parse_status = "partial"
                doc.metadata["warning"] = "部分页面无可提取文字，可在多媒体页面选择页码进行 OCR"
    for i, (name, meta, _) in enumerate(islice(assets(raw, ext), 12)):
        doc.parse_status = "partial"
        doc.metadata.setdefault("assets", []).append({"name": name, **meta})
        yield Part(
            location=name,
            slide_number=meta.get("slide_number"),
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
        sections = {}
        for part in fn(raw, doc):
            if len(doc.content) >= 400:
                doc.parse_status = "partial"
                break
            if (
                doc.file_type in {".txt", ".md", ".pptx", ".docx", ".pdf"}
                and "asset" not in part.metadata
            ):
                for line in part.content.splitlines():
                    match = re.match(
                        r"^\s*#*\s*(实验|步骤|任务|习题|思考题|问题)\s*([一二三四五六七八九十\d]+)",
                        line,
                    )
                    if match:
                        level = 1 if match[1] == "实验" else 2
                        sections = {k: v for k, v in sections.items() if k < level}
                        sections[level] = match[0].strip()
                if sections:
                    part.metadata["sections"] = list(sections.values())
                if re.search(r"公式原文片段|\\(?:frac|sum)|\w+\s*=\s*\S", part.content):
                    part.metadata["formula_context"] = (
                        doc.content[-1].content[-180:] if doc.content else ""
                    )
            doc.content.append(part)
        if not doc.content and doc.parse_status == "ok":
            doc.parse_status = "partial"
    except Exception as exc:
        doc.parse_status = "partial" if doc.content else "error"
        doc.metadata["error"] = type(exc).__name__
    return doc
