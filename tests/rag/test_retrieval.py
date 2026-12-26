"""检索实验只使用临时课程目录和本机已存在的权重。"""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from labmate.api.rag import mount_rag
from labmate.api.tasks import Tasks
from labmate.course import courses
from labmate.knowledge import Library
from labmate.rag import configure_local, index_vectors
from labmate.rag.chunks import queries
from labmate.rag.models import CROSS, DENSE, available

ROOT = Path(__file__).resolve().parents[2]


def setup(root, text="串口初始化，UART 配置。"):
    for course, job, body in [
        ("dsp", "01", text),
        ("dsp", "02", "其他实验"),
        ("mcu", "01", "隔离测试"),
    ]:
        dest = root / "courses" / course / "jobs" / job
        dest.mkdir(parents=True)
        (dest / "a.txt").write_text(body, "utf8")
    return root / "courses" / "dsp" / "jobs" / "01" / "a.txt"


def library(root, mode="structure"):
    return Library(root, courses()["dsp"], "01", False, chunking=mode)


@pytest.mark.parametrize("strategy", ["fixed", "recursive", "structure", "parent_child"])
def test_preserve_locations_and_context(tmp_path, strategy):
    body = "实验一\n" + "信号处理频率。" * 46 + "\n步骤2 计算采样率。"
    setup(tmp_path, body)
    lib = library(tmp_path, strategy)
    assert len(lib.units) > 1
    assert "".join(u.text for u in lib.units.values()) == body
    ev = lib.search("采样率")[0]
    assert ev.content == body and ev.line_range == (1, 3)
    hit = lib.explanation["items"][0]
    assert ev.content[hit["begin"] : hit["end"]] == hit["match"] and hit["rank"]["bm25"] == 1
    assert "其他实验" not in ev.content and "隔离测试" not in ev.content


def test_expansion_and_missing_weights(tmp_path):
    setup(tmp_path, "仅给出 USART 参考。")
    lib = library(tmp_path)
    assert lib.search("串口") == []
    assert "串口" in queries("串口", True, True)
    configure_local(lib, "rerank", rewrite=True, multi=True)
    assert lib.search("串口") and lib.warning and lib.mode == "bm25"
    assert len(lib.explanation["queries"]) >= 2


def test_versioned_vectors_and_late_writes(tmp_path):
    path = setup(tmp_path)
    lib = library(tmp_path)
    uid = next(iter(lib.units))
    key = next(iter(lib.docs))
    # 固定数值仅验证 SQLite 的写入、隔离和失效，不参与检索打分。
    row = (uid, key, lib.versions[key], [0.1, 0.2])
    store = lib.vector_store
    store.put("v1", [row])
    assert store.get("v1", [uid]) and not store.get("v2", [uid])
    path.write_text("替代内容", "utf8")
    updated = library(tmp_path)
    store.put("v1", [row])
    assert not store.get("v1", [uid])
    uid = next(iter(updated.units))
    store.put("v2", [(uid, key, updated.versions[key], [0.1, 0.2])])
    os.replace(path, tmp_path / "outside.txt")
    assert not library(tmp_path).units and not store.get("v2", [uid])
    with closing(sqlite3.connect(lib.db)) as conn:
        assert not conn.execute("SELECT 1 FROM docs WHERE id=?", (key,)).fetchone()


def test_rag_api(tmp_path):
    setup(tmp_path)
    tasks = Tasks(tmp_path)
    app = FastAPI()
    mount_rag(app, tasks)
    scope = {"course_id": "dsp", "job": "01", "chunking": "parent_child"}
    with TestClient(app) as client:
        assert client.get("/api/rag/status").json()["dense"] is False
        row = client.post("/api/rag/chunks", json=scope).json()
        assert row["documents"] == 1 and row["items"][0]["method"] == "txt"
        query = {**scope, "query": "串口", "mode": "bm25"}
        trace = client.post("/api/rag/search", json=query).json()
        key = trace["stages"]["bm25"][0]
        assert trace["origins"][key]["path"] == "task/a.txt" and not trace["adopted"]
        tasks.db.put("tasks", "1" * 32, {"course_id": "mcu", "demo": False, "job": "01"})
        assert (
            client.post("/api/rag/search", json={**query, "task_id": "1" * 32}).status_code == 404
        )
        assert client.post("/api/rag/search", json={**query, "mode": "online"}).status_code == 422
    tasks.close()


def test_result_matches_dataset():
    folder = ROOT / "evals" / "rag"
    data = json.loads((folder / "results.json").read_text("utf8"))
    assert (
        data["dataset_sha256"]
        == hashlib.sha256((folder / "cases.json").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    )
    for run in data["runs"]:
        if run["status"] == "measured":
            assert run["count"] == len(run["details"]) and run["p95_ms"] >= 0
            assert 0 <= run["metrics"]["Recall@1"] <= run["metrics"]["Recall@10"] <= 1


@pytest.mark.skipif(
    not all(available(ROOT, n) for n in [DENSE, CROSS]), reason="本机未安装两款 BGE 权重"
)
def test_real_local_encoder_and_cross_encoder(tmp_path):
    path = setup(tmp_path)
    (path.parent / "b.txt").write_text("排序算法的空间复杂度。", "utf8")
    lib = configure_local(library(tmp_path), "rerank", root=ROOT)
    assert lib.search("串口配置", 1)[0].file_path == "task/a.txt"
    assert lib.mode == "hybrid_rerank" and lib.explanation["new_vectors"] == 2
    assert set(lib.explanation["stages"]) == {"bm25", "dense", "rrf", "rerank"}
    assert index_vectors(configure_local(library(tmp_path), "dense", root=ROOT))[1] == 0
