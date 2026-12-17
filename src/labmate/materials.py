"""只读材料目录。模型只能提交本次扫描分配的文件编号。"""

import io
import os
import re
import stat
import zipfile
from collections.abc import Iterator
from pathlib import Path

from .models import AgentState, Evidence, FileInfo

KINDS = {
    "text": {".txt", ".md", ".csv", ".tsv", ".log", ".json", ".rst"},
    "code": {".py", ".c", ".h", ".cpp", ".hpp", ".m", ".cc", ".java"},
    "document": {".pdf", ".docx", ".pptx"},
}
MAX_SIZE = 8 * 1024 * 1024
MAX_FILES = 120
CHUNK_SIZE = 1800
Part = tuple[str, str]


def is_link(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _root(path: Path) -> Path:
    if is_link(path) or not path.is_dir():
        raise ValueError("授权目录必须是存在的普通目录")
    return path.resolve(strict=True)


def _version(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink


class Catalog:
    """课程资料只挂载指定课程子目录，任务目录与课程库必须互不包含。"""

    kinds = KINDS
    size_limit = MAX_SIZE

    def __init__(self, task: Path, course_id: str, courses: Path | None = None):
        if not re.fullmatch(r"[\w-]{1,60}", course_id):
            raise ValueError("课程编号仅支持文字、数字、下划线和短横线")
        self.course_id = course_id
        self.roots = {"task": _root(task)}
        if courses is not None:
            base = _root(courses)
            if self.roots["task"].is_relative_to(base) or base.is_relative_to(self.roots["task"]):
                raise ValueError("请将作业目录与课程库分开")
            target = _root(base / course_id)
            if target.parent != base:
                raise ValueError("非法课程目录")
            self.roots["course"] = target
        self.files: dict[str, FileInfo] = {}
        self._versions: dict[str, tuple] = {}
        for scope, root in self.roots.items():
            self._scan(scope, root)
        self._index: dict[tuple, Evidence] = {}

    def _scan(self, scope: str, folder: Path) -> None:
        for path in sorted(folder.iterdir(), key=lambda p: p.name):
            if (
                path.name.startswith((".", "~$"))
                or path.name in {"__pycache__", "node_modules", "runs"}
                or is_link(path)
            ):
                continue
            if path.is_dir():
                self._scan(scope, path)
                continue
            kind = next((k for k, exts in self.kinds.items() if path.suffix.lower() in exts), None)
            info = path.stat()
            if not kind or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                continue
            if len(self.files) >= MAX_FILES:
                raise ValueError(f"材料超过 {MAX_FILES} 个，请缩小授权目录")
            fid = f"F{len(self.files) + 1:04}"
            self.files[fid] = FileInfo(
                file_id=fid,
                file_name=path.relative_to(self.roots[scope]).as_posix(),
                scope=scope,
                kind=kind,
                size=info.st_size,
            )
            self._versions[fid] = _version(info)

    def _read(self, item: FileInfo) -> bytes:
        root = self.roots[item.scope]
        path = root / item.file_name
        if (
            is_link(root)
            or any(is_link(p) for p in (path, *path.parents) if p.is_relative_to(root))
            or not path.resolve(strict=True).is_relative_to(root)
        ):
            raise ValueError("路径不再属于授权目录")
        if item.size > self.size_limit:
            raise ValueError("材料超过读取上限，请提供较小文件")
        version = self._versions[item.file_id]
        if _version(path.stat()) != version:
            raise ValueError("扫描后材料发生变化，请重新开始任务")
        with path.open("rb") as stream:
            if _version(os.fstat(stream.fileno())) != version:
                raise ValueError("文件已替换")
            raw = stream.read(self.size_limit + 1)
            if len(raw) != item.size or _version(os.fstat(stream.fileno())) != version:
                raise ValueError("读取期间文件发生变化")
            return raw

    def parts(self, fid: str, kind: str) -> Iterator[Part]:
        item = self.files.get(fid)
        if not item or item.kind != kind:
            raise ValueError("无权访问该编号或工具与文件类型不匹配")
        data = self._read(item)
        if kind == "document":
            for location, content in _document(data, Path(item.file_name).suffix.lower()):
                yield from _chunks(location, content)
        else:
            yield from _lines(data)

    def cite(self, state: AgentState, fid: str, part: Part) -> Evidence:
        """只对本轮将返回的片段编号，重复读取同一位置复用编号。"""
        location, content = part
        key = (state.task_id, fid, location, content)
        if key not in self._index:
            item = self.files[fid]
            ev = Evidence(
                evidence_id=f"E{len(state.evidence) + 1:04}",
                file_id=fid,
                file_name=item.file_name,
                source_location=location,
                content=content,
                source_type=item.kind,
            )
            state.evidence.append(ev)
            self._index[key] = ev
        return self._index[key]


def _lines(data: bytes) -> Iterator[Part]:
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        source = data.decode("gb18030")
    if "\0" in source:
        raise ValueError("请提供 UTF-8 或 GB18030 文本")
    group = []
    start = 1
    length = 0
    for n, line in enumerate(source.splitlines(), 1):
        if group and length + len(line) + 1 > CHUNK_SIZE:
            if any(line.strip() for line in group):
                yield f"L{start}-L{n - 1}", "\n".join(group)
            group, length = [], 0
        if len(line) > CHUNK_SIZE:
            yield from _chunks(f"L{n}", line)
            continue
        if not group:
            start = n
        group.append(line)
        length += len(line) + 1
    if any(line.strip() for line in group):
        yield f"L{start}-L{n}", "\n".join(group)


def _chunks(location: str, content: str) -> Iterator[Part]:
    for start in range(0, len(content), CHUNK_SIZE):
        piece = content[start : start + CHUNK_SIZE]
        if piece.strip():
            suffix = f" 字符{start + 1}-{start + len(piece)}" if len(content) > CHUNK_SIZE else ""
            yield location + suffix, piece


def _document(data: bytes, ext: str) -> Iterator[Part]:
    """内存中提取可选择的文字，不执行宏、脚本、外链或内嵌程序。"""
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("不支持加密 PDF")
        for i, page in enumerate(reader.pages, 1):
            yield f"第{i}页", page.extract_text() or ""
        return

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if (
            len(archive.filelist) > 3000
            or sum(p.file_size for p in archive.filelist) > 48 * 1024 * 1024
        ):
            raise ValueError("Office 文件解压后超过限制")
    if ext == ".docx":
        from docx import Document

        doc = Document(io.BytesIO(data))
        for i, paragraph in enumerate(doc.paragraphs, 1):
            yield f"段落{i}", paragraph.text
        for i, table in enumerate(doc.tables, 1):
            for j, row in enumerate(table.rows, 1):
                yield f"表{i}行{j}", " | ".join(cell.text for cell in row.cells)
    elif ext == ".pptx":
        from pptx import Presentation

        for i, slide in enumerate(Presentation(io.BytesIO(data)).slides, 1):
            for j, shape in enumerate(slide.shapes, 1):
                loc = f"幻灯片{i}形状{j}"
                if shape.has_text_frame:
                    yield loc, shape.text
                elif shape.has_table:
                    for k, row in enumerate(shape.table.rows, 1):
                        yield f"{loc}行{k}", " | ".join(cell.text for cell in row.cells)
