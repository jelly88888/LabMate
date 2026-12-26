"""仅评测真实的本地检索。与 Agent 任务评测和生成模型能力分开报告。"""

import argparse
import hashlib
import json
import math
import statistics
import tempfile
from pathlib import Path
from time import perf_counter

from labmate.course import courses
from labmate.knowledge import Library
from labmate.rag import configure_local, index_vectors
from labmate.rag.models import CROSS, DENSE, SPECS, available

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODES = {"bm25": "bm25", "dense": "dense", "hybrid": "hybrid_rrf", "rerank": "hybrid_rerank"}


def metrics(ranked, relevant):
    gold = set(relevant)
    if not gold or len(ranked) != len(set(ranked)):
        raise ValueError("应提供有效标注和去重后的结果")
    rr = next((1 / i for i, key in enumerate(ranked[:10], 1) if key in gold), 0.0)
    result = {"MRR": rr}
    for k in (1, 3, 5, 10):
        flags = [key in gold for key in ranked[:k]]
        dcg = sum(hit / math.log2(i + 2) for i, hit in enumerate(flags))
        ideal = sum(1 / math.log2(i + 2) for i in range(min(k, len(gold))))
        result.update(
            {
                f"Recall@{k}": sum(flags) / len(gold),
                f"Precision@{k}": sum(flags) / k,
                f"nDCG@{k}": dcg / ideal,
            }
        )
    return result


def measure(data, mode, root):
    """每组独立建库。模型会话可复用，其加载时间不并入索引时间。"""
    details = []
    index = load = 0
    for cid, group in data.items():
        folder = root / "courses" / cid / "knowledge"
        folder.mkdir(parents=True)
        for i, doc in enumerate(group["documents"], 1):
            (folder / f"p{i:02d}.txt").write_text(doc, "utf8")
        course = courses(root)[cid]
        started = perf_counter()
        lib = Library(root, course, None, False)
        index += perf_counter() - started
        started = perf_counter()
        configure_local(lib, mode, root=ROOT)
        if lib.warning:
            raise RuntimeError(lib.warning)
        load += perf_counter() - started
        if mode != "bm25":
            started = perf_counter()
            index_vectors(lib)
            index += perf_counter() - started
        for q, gold in group["queries"]:
            if not set(gold) <= set(range(1, 1 + len(group["documents"]))):
                raise ValueError("标注引用了未提供的文档")
            started = perf_counter()
            hits = lib.search(q, 10)
            ms = (perf_counter() - started) * 1000
            if lib.mode != MODES[mode] or lib.warning:
                raise RuntimeError(f"拒绝记录降级后的成绩 {lib.mode}: {lib.warning}")
            ranking = [int(Path(e.file_path).stem[1:]) for e in hits]
            details.append(
                {
                    "course": cid,
                    "query": q,
                    "relevant": gold,
                    "ranking": ranking,
                    "ms": round(ms, 3),
                }
            )
    scores = [metrics(row["ranking"], row["relevant"]) for row in details]
    times = sorted(row["ms"] for row in details)
    return {
        "mode": mode,
        "status": "measured",
        "count": len(details),
        "metrics": {k: round(statistics.mean(score[k] for score in scores), 6) for k in scores[0]},
        "avg_ms": round(statistics.mean(times), 3),
        "p95_ms": times[math.ceil(0.95 * len(times)) - 1],
        "index_ms": round(index * 1000, 3),
        "session_ms": round(load * 1000, 3),
        "details": details,
    }


def run():
    source = (HERE / "cases.json").read_bytes().replace(b"\r\n", b"\n")
    data = json.loads(source)
    records = []
    for mode in MODES:
        need = [] if mode == "bm25" else [DENSE, CROSS] if mode == "rerank" else [DENSE]
        missing = [name for name in need if not available(ROOT, name)]
        if missing:
            entry = {"mode": mode, "status": "skipped", "missing": missing}
        else:
            with tempfile.TemporaryDirectory() as tmp:
                entry = measure(data, mode, Path(tmp))
        records.append(entry)
        print({k: v for k, v in entry.items() if k != "details"}, flush=True)
    return {
        "dataset_sha256": hashlib.sha256(source).hexdigest(),
        "document_count": sum(len(group["documents"]) for group in data.values()),
        "models": {name: SPECS[name][0] for name in SPECS},
        "runs": records,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "results.json")
    args = parser.parse_args()
    results = run()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", "utf8")
