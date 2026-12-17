"""按课程和任务挂载材料，SQLite 增量缓存，词项 BM25 与可选真实语义向量检索。"""

import hashlib
import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from .course import Course, roots
from .domain import Document, Evidence, digest
from .materials import KINDS, Catalog, is_link
from .parsers import EXTRA, IMAGES, assets, parse
from .registry import ToolError

INDEX_VERSION = "v2.2"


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
    for word in set(terms(query)):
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
    ):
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
            conn.execute("CREATE TABLE IF NOT EXISTS vectors(id TEXT PRIMARY KEY, value TEXT)")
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
                    docid = "D" + digest(str(folder), course.course_id, context, name)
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
                            extraction_method="metadata"
                            if "asset" in part.metadata
                            else ext.lstrip("."),
                        )
                        self.parts[key] = ev
                        self.by_doc[docid].append(key)
                        self.corpus[key] = Counter(terms(info.file_name + " " + part.content))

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
        raw = cat._read(item)
        doc = self.docs[docid]
        if hashlib.sha256(raw).hexdigest() != doc.file_hash:
            raise ToolError("material_changed")
        for n, (name, meta, data) in enumerate(assets(raw, doc.file_type)):
            if n == index:
                return name, meta, data
        raise ToolError("unknown_asset")

    def _semantic(self, query, keys):
        provider = self.embedder
        with closing(sqlite3.connect(self.db)) as conn, conn:
            vectors = {}
            missing = []
            for key in keys:
                row = conn.execute(
                    "SELECT value FROM vectors WHERE id=?", (provider.embedding_id + key,)
                ).fetchone()
                if row:
                    vectors[key] = json.loads(row[0])
                else:
                    missing.append(key)
            for i in range(0, len(missing), 24):
                batch = missing[i : i + 24]
                got = provider.embed([self.parts[k].content for k in batch])
                for key, vector in zip(batch, got, strict=True):
                    vectors[key] = vector
                    conn.execute(
                        "INSERT OR REPLACE INTO vectors VALUES(?,?)",
                        (provider.embedding_id + key, json.dumps(vector)),
                    )
            q = provider.embed([query])[0]
            self.vector_scores = {key: cosine(q, vectors[key]) for key in keys}
            return sorted(keys, key=self.vector_scores.get, reverse=True)

    def search(self, query: str, k: int = 5, source: str | None = None, *, mode="hybrid"):
        subset = {
            key: v
            for key, v in self.corpus.items()
            if not source or self.parts[key].source_type == source
        }
        self.scores = {}
        ranking = bm25(query, subset, scores_out=self.scores)
        self.mode = "bm25"
        if self.embedder and subset and mode != "bm25":
            try:
                semantic = self._semantic(query, list(subset))
                if mode == "embedding":
                    ranking = semantic
                    self.scores = self.vector_scores
                    self.mode = "embedding"
                else:
                    self.scores = Counter()
                    for listing in (ranking, semantic):
                        for rank, key in enumerate(listing, 1):
                            self.scores[key] += 1 / (60 + rank)
                    ranking = rrf(ranking, semantic)
                    self.mode = "hybrid_rrf"
            except Exception as exc:
                self.warning = "embedding_unavailable:" + type(exc).__name__
                self.embedder = None
        return [self.parts[key] for key in ranking[:k]]
