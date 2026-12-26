"""本地检索策略。所有模型均需预先安装，运行任务时不会下载。"""

import math
from collections import Counter
from time import perf_counter

from ..domain import digest
from .chunks import queries, units
from .models import CROSS, DENSE, load


def configure_local(lib, mode="hybrid", *, root=None, rewrite=False, multi=False):
    if mode not in {"bm25", "dense", "hybrid", "rerank"}:
        raise ValueError("无此检索模式")
    lib.requested_mode = mode
    lib.rewrite = rewrite
    lib.multi = multi
    lib.embedder = lib.reranker = None
    lib.warning = None
    if mode != "bm25":
        try:
            lib.embedder = load(root or lib.root, DENSE)
            if mode == "rerank":
                lib.reranker = load(root or lib.root, CROSS)
        except Exception as exc:
            missing = "重排模型" if lib.embedder else "向量模型"
            lib.warning = f"{missing}未就绪 ({type(exc).__name__})"
    return lib


def prepare(lib):
    from ..knowledge import terms

    lib.units = {}
    lib.unit_corpus = {}
    for key, ev in lib.parts.items():
        for unit in units(ev, lib.chunking):
            uid = digest(key, str(unit.start), str(unit.end))
            lib.units[uid] = unit
            heading = str(ev.metadata.get("heading") or "")
            name = lib.docs[ev.document_id].file_name
            lib.unit_corpus[uid] = Counter(terms(" ".join([name, heading, unit.text])))


def index_vectors(lib, keys=None):
    """传入的检索单元必须来自当前的 Library，不能按客户端提供的 id 查询向量。"""
    if keys is None:
        keys = list(lib.units)
    provider = lib.embedder
    vectors = lib.vector_store.get(provider.embedding_id, keys)
    pending = [k for k in keys if k not in vectors]
    for i in range(0, len(pending), 24):
        batch = pending[i : i + 24]
        encoded = provider.embed([lib.units[k].text for k in batch])
        writes = []
        for key, vec in zip(batch, encoded, strict=True):
            ev = lib.parts[lib.units[key].evidence_id]
            writes.append((key, ev.document_id, lib.versions[ev.document_id], vec))
            vectors[key] = vec
        lib.vector_store.put(provider.embedding_id, writes)
    return vectors, len(pending)


def combine(boards):
    if len(boards) == 1:
        return boards[0]
    scores = Counter()
    for board in boards:
        for rank, key in enumerate(board, 1):
            scores[key] += 1 / (60 + rank)
    return dict(scores.most_common())


def parents(lib, ranked):
    result = {}
    for unit in ranked:
        result.setdefault(lib.units[unit].evidence_id, unit)
    return result


def search(lib, query, k, source, mode):
    from ..knowledge import bm25, cosine

    started = perf_counter()
    expanded = queries(query, lib.rewrite, lib.multi)
    if not expanded:
        raise ValueError("检索词不能为空")
    subset = {
        key: lib.unit_corpus[key]
        for key, u in lib.units.items()
        if not source or lib.parts[u.evidence_id].source_type == source
    }
    lexical = []
    for q in expanded:
        scores = {}
        board = bm25(q, subset, scores_out=scores)
        lexical.append({uid: scores[uid] for uid in board})
    selected = combine(lexical)
    stages = {"bm25": selected}
    lib.mode = "bm25"
    added = None
    if lib.embedder and subset and mode != "bm25":
        try:
            vectors, added = index_vectors(lib, list(subset))
            dense = []
            for q in expanded:
                vector = (
                    lib.embedder.embed_query(q)
                    if hasattr(lib.embedder, "embed_query")
                    else lib.embedder.embed([q])[0]
                )
                sims = {key: cosine(vector, vectors[key]) for key in subset}
                dense.append(dict(sorted(sims.items(), key=lambda x: -x[1])))
            semantic = combine(dense)
            stages["dense"] = semantic
            if mode in {"embedding", "dense"}:
                selected = semantic
                lib.mode = mode
            else:
                stages["rrf"] = selected = combine([selected, semantic])
                lib.mode = "hybrid_rrf"
        except Exception as exc:
            lib.warning = "embedding_unavailable:" + type(exc).__name__
            lib.embedder = None
    if mode == "rerank" and lib.reranker and lib.mode == "hybrid_rrf":
        try:
            shortlist = list(parents(lib, selected).values())[: max(20, k)]
            logits = lib.reranker.rerank(query, [lib.units[u].text for u in shortlist])
            if any(not math.isfinite(v) for v in logits):
                raise ValueError("重排分值非法")
            selected = dict(sorted(zip(shortlist, logits, strict=True), key=lambda pair: -pair[1]))
            stages["rerank"] = selected
            lib.mode = "hybrid_rerank"
        except Exception as exc:
            lib.warning = "rerank_unavailable:" + type(exc).__name__
    rankings = {
        name: {key: i for i, key in enumerate(parents(lib, board), 1)}
        for name, board in stages.items()
    }
    winners = parents(lib, selected)
    ids = list(winners)[:k]
    lib.scores = {key: selected[winners[key]] for key in ids}
    items = []
    for key in ids:
        unit = lib.units[winners[key]]
        items.append(
            {
                "evidence_id": key,
                "match": unit.text,
                "begin": unit.start,
                "end": unit.end,
                "rank": {name: board.get(key) for name, board in rankings.items()},
                "score": lib.scores[key],
            }
        )
    lib.explanation = {
        "query": query,
        "queries": expanded,
        "mode": lib.mode,
        "requested": mode,
        "chunking": lib.chunking,
        "units": len(subset),
        "new_vectors": added,
        "warning": lib.warning,
        "items": items,
        "stages": {name: list(ordered)[: max(k, 20)] for name, ordered in rankings.items()},
        "ms": round((perf_counter() - started) * 1000, 3),
    }
    return [lib.parts[key] for key in ids]
