"""按课程和任务挂载材料，SQLite 增量缓存，词项 BM25 与可选真实语义向量检索。"""

import hashlib
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from pydantic import SecretStr

from .course import Course, roots
from .domain import Document, Evidence, digest
from .materials import KINDS, Catalog, is_link
from .parsers import EXTRA, IMAGES, assets, parse
from .rag import prepare, search
from .rag.store import SQLiteVectorStore, VectorStore, synchronize
from .registry import ToolError

INDEX_VERSION = "media3-rag1"


def protect(doc, secret):
    """在写入本地索引之前过滤已配置的密钥和常见凭据字段。"""

    def scrub(obj):
        if isinstance(obj, str):
            if secret:
                obj = obj.replace(secret, "[REDACTED]")
            obj = re.sub(r"(?i)\bBearer\s+[\w.~+/=-]+|\bsk-[A-Za-z0-9_-]{10,}", "[REDACTED]", obj)
            return re.sub(
                r"""(?i)((?:api[_-]?key|lab_key|access_token|password)['"]?\s*[:=]\s*['"]?)[^\s,'"}]+""",
                r"\1[REDACTED]",
                obj,
            )
        if isinstance(obj, list):
            return [scrub(v) for v in obj]
        if isinstance(obj, dict):
            return {scrub(k): scrub(v) for k, v in obj.items()}
        return obj

    payload = doc.model_dump(mode="json")
    payload["content"] = scrub(payload["content"])
    payload["metadata"] = scrub(payload["metadata"])
    return Document.model_validate(payload)


class ExtendedCatalog(Catalog):
    kinds = {**KINDS, "document": KINDS["document"] | EXTRA}
    size_limit = 64 * 1024**2


def classify(scope, name, ext):
    if scope != "task":
        return scope
    if re.search(r"历史|往届|history|historical", name, re.I):
        return "historical_report"
    if ext in KINDS["code"]:
        return "source_code"
    if re.search(r"教师|老师|通知|要求|teacher|requirements", name, re.I):
        return "teacher_requirement"
    if re.search(r"指导|手册|guide", name, re.I):
        return "experiment_guide"
    if re.search(r"模板|template", name, re.I):
        return "template"
    if ext in IMAGES:
        return "screenshot"
    if ext in {".mp4", ".mov", ".avi", ".mkv"}:
        return "video"
    if re.search(r"补充|说明|statement", name, re.I):
        return "user_statement"
    if (
        re.search(r"结果|运行|输出|现象|实测|观察|result|output|observ", name, re.I)
        or ext == ".log"
    ):
        return "experiment_result"
    if ext in {".csv", ".xls", ".xlsx", ".tsv"}:
        return "data"
    return "lecture" if ext == ".pptx" else "unknown"


def terms(text):
    tokens = []
    for word in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.casefold()):
        if word[0].isascii():
            tokens.extend([word, *word.split("_")] if "_" in word else [word])
        else:
            tokens.extend(word)
            tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
    return tokens


def bm25(query: str, corpus: dict[str, Counter], *, scores_out=None) -> list[str]:
    if not corpus:
        return []
    scores = Counter()
    n = len(corpus)
    avg = sum(c.total() for c in corpus.values()) / n or 1
    for word in sorted(set(terms(query))):
        df = sum(word in c for c in corpus.values())
        idf = math.log1p((n - df + 0.5) / (df + 0.5))
        for key, c in corpus.items():
            f = c[word]
            if f:
                scores[key] += idf * f * 2.5 / (f + 1.5 * (0.25 + 0.75 * c.total() / avg))
    if scores_out is not None:
        scores_out.update(scores)
    return [key for key, _ in scores.most_common()]


def rrf(*rankings):
    scores = Counter()
    for ranking in rankings:
        for i, k in enumerate(ranking, 1):
            scores[k] += 1 / (60 + i)
    return [key for key, _ in scores.most_common()]


def cosine(x, y):
    if len(x) != len(y) or not x or any(not math.isfinite(v) for v in x + y):
        raise ValueError("向量维度或数值非法")
    return sum(a * b for a, b in zip(x, y, strict=True)) / (math.hypot(*x) * math.hypot(*y))


class Library:
    """检索只在本次扫描白名单中计算。过期缓存不会进入当前候选集。"""

    def __init__(
        self,
        root: Path,
        course: Course,
        job: str | None,
        demo: bool | None = None,
        *,
        secret: str = "",
        rebuild: bool = False,
        chunking: str = "structure",
        episode_namespace: str = "",
    ):
        if chunking not in {"fixed", "recursive", "structure", "parent_child"}:
            raise ValueError("未知切分策略")
        self.root = root
        self._ocr_secret = SecretStr(secret)
        self.chunking = chunking
        self.reranker = None
        self.rewrite = self.multi = False
        self.requested_mode = None
        self.explanation = {}
        self.versions = {}
        self.course = course
        self.job = job or ""
        self.demo, folders = roots(root, course, job, demo)
        self.sources = {}
        self.docs = {}
        self.parts: dict[str, Evidence] = {}
        self.by_doc = {}
        self.corpus = {}
        self.changed = 0
        self.cache_hits = 0
        self.mode = "bm25"
        self.warning = None
        self.embedder = None
        cache = root / ".labmate"
        if cache.is_symlink() or (cache.exists() and is_link(cache)):
            raise ValueError("不能使用链接缓存目录")
        cache.mkdir(exist_ok=True)
        self.db = cache / "knowledge.sqlite3"
        if self.db.is_symlink() or (
            self.db.exists() and (is_link(self.db) or self.db.stat().st_nlink != 1)
        ):
            raise ValueError("不允许链接数据库")
        with closing(sqlite3.connect(self.db, timeout=20)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, version TEXT, payload TEXT)"
            )
            # 在线/本地向量共用版本化缓存。原 v2 旧表不再读取。
            has_ocr = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr'"
            ).fetchone()
            scopes = {s: {} for s in ("lecture", "historical_report", "template")}
            if self.job:
                scopes["task"] = {}
            if not self.demo:
                scopes["personal"] = {}
            for scope, folder in folders.items():
                catalog = ExtendedCatalog(folder, course.course_id)
                for info in catalog.files.values():
                    if (
                        scope == "template"
                        and course.default_template
                        and info.file_name != course.default_template
                    ):
                        continue
                    context = self.job if scope == "task" else ""
                    name = f"{scope}/{info.file_name}"
                    docid = "D" + digest(
                        (episode_namespace + "/" + scope)
                        if episode_namespace and demo
                        else str(folder),
                        course.course_id,
                        context,
                        name,
                    )
                    ext = Path(info.file_name).suffix.lower()
                    doc = Document(
                        document_id=docid,
                        file_name=info.file_name,
                        file_path=name,
                        file_type=ext,
                        course_id=course.course_id,
                        experiment_id=context,
                        file_hash="",
                        source_type=classify(scope, info.file_name, ext),
                    )
                    self.sources[docid] = (catalog, info)
                    try:
                        raw = catalog._read(info)
                    except (ValueError, OSError) as exc:
                        doc.parse_status = "error"
                        doc.metadata["error"] = type(exc).__name__
                    else:
                        doc.file_hash = hashlib.sha256(raw).hexdigest()
                        version = INDEX_VERSION + doc.file_hash
                        row = conn.execute(
                            "SELECT payload FROM docs WHERE id=? AND version=?", (docid, version)
                        ).fetchone()
                        if row and not rebuild and (not secret or secret not in row[0]):
                            doc = Document.model_validate_json(row[0])
                            self.cache_hits += 1
                        else:
                            doc = protect(parse(doc, raw), secret)
                            self.changed += 1
                            conn.execute(
                                "INSERT OR REPLACE INTO docs VALUES(?,?,?)",
                                (docid, version, doc.model_dump_json()),
                            )
                    if has_ocr:
                        from .media.ocr import attach_ocr

                        attach_ocr(conn, doc, secret)
                    self.docs[docid] = doc
                    self.by_doc[docid] = []
                    for i, part in enumerate(doc.content):
                        key = "E" + digest(
                            docid, doc.file_hash, str(i), part.location, part.content
                        )
                        ev = Evidence(
                            **part.model_dump(),
                            evidence_id=key,
                            document_id=docid,
                            source_type=doc.source_type,
                            file_path=name,
                            course_id=doc.course_id,
                            experiment_id=context,
                            file_hash=doc.file_hash,
                            extraction_method="ocr"
                            if part.metadata.get("ocr")
                            else "metadata"
                            if "asset" in part.metadata
                            else ext.lstrip("."),
                        )
                        self.parts[key] = ev
                        self.by_doc[docid].append(key)
                        self.corpus[key] = Counter(terms(info.file_name + " " + part.content))

                    self.versions[docid] = digest(INDEX_VERSION, doc.file_hash, *self.by_doc[docid])
                    scopes[scope][docid] = self.versions[docid]
            for scope, files in scopes.items():
                if scope == "template" and course.default_template:
                    # 未挂载的其他模板无删除授权，仅更新本次所选模板。
                    if not files:
                        continue
                identity = digest(
                    course.course_id, str(self.demo), scope, self.job if scope == "task" else ""
                )
                synchronize(
                    conn, identity, files, prune=scope != "template" or not course.default_template
                )
        self.vector_store: VectorStore = SQLiteVectorStore(self.db)
        prepare(self)

    def listing(self):
        return [
            {
                **doc.model_dump(exclude={"content", "metadata"}),
                "chunks": len(doc.content),
                "assets": len(doc.metadata.get("assets", [])),
                "error": doc.metadata.get("error"),
            }
            for doc in self.docs.values()
        ]

    def image(self, docid: str, index: int):
        if docid not in self.sources:
            raise ToolError("unknown_document")
        cat, item = self.sources[docid]
        try:
            raw = cat._read(item)
        except (ValueError, OSError):
            raise ToolError("material_changed") from None
        doc = self.docs[docid]
        if hashlib.sha256(raw).hexdigest() != doc.file_hash:
            raise ToolError("material_changed")
        for n, (name, meta, data) in enumerate(assets(raw, doc.file_type)):
            if n == index:
                return name, meta, data
        raise ToolError("unknown_asset")

    def search(self, query: str, k: int = 5, source: str | None = None, *, mode=None):
        chosen = mode or self.requested_mode or ("hybrid" if self.embedder else "bm25")
        return search(self, query, k, source, chosen)
