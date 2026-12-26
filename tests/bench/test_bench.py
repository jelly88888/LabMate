"""评测单独测试权限、真实工具、故障注入、指标空值、浏览器后端和修复复跑。"""

from collections import defaultdict
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from labmate.api.app import create_app
from labmate.api.bench import mount_bench
from labmate.bench import RunConfig, checked_labels, compare, fixture, metrics, run, samples
from labmate.config import Settings


def test_holdout_independent():
    rows = samples(RunConfig(split="all", limit=150))
    assert len(rows) >= 100 and len({r["id"] for r in rows}) == len(rows)
    splits = defaultdict(set)
    for c in rows:
        splits[c["family"]].add(c["split"])
    assert all(len(s) == 1 for s in splits.values())
    for cid in ("ds", "mcu", "dsp"):
        assert {
            "missing_guide",
            "missing_result",
            "missing_code",
            "history",
            "append",
            "foreign",
            "lectures",
            "image",
            "ocr",
            "video",
            "conflict",
            "long",
            "revision",
            "interrupt",
            "provider",
            "unknown_tool",
            "citation",
            "template",
            "wrong_lecture",
        } <= {c["category"] for c in rows if c["course"] == cid}


def test_reject_traversal(tmp_path):
    with pytest.raises(ValueError):
        fixture(tmp_path, {"course": "ds", "materials": {"../../x.txt": "secret"}})
    assert not (tmp_path / "x.txt").exists()


@pytest.mark.parametrize("values", [{"provider": "live", "strategy": "react"}, {"judge": True}])
def test_no_unapproved_call(values):
    cfg = RunConfig(**values, budget=1)
    settings = Settings(input_price=3, output_price=2)
    with pytest.raises(PermissionError):
        run(cfg, settings=settings)
    with pytest.raises(PermissionError):
        run(cfg, settings=Settings(), confirmed=True)
    with pytest.raises(ValueError):
        compare(cfg, "retrieval")
    assert not any(
        "fault" in c for c in samples(cfg.model_copy(update={"split": "all", "limit": 150}))
    )


@pytest.mark.parametrize(
    "key",
    [
        "mcu-baud-ocr",
        "ds-queue-missing_code",
        "ds-poly-template",
        "mcu-capture-citation",
        "dsp-psd-unknown_tool",
        "dsp-trend-arguments",
        "mcu-dac-provider",
        "ds-bfs-foreign",
        "dsp-fft-supplement",
    ],
)
def test_mock_trace(key):
    data = run(RunConfig(split="all", case_id=key, provider="mock"))
    row = data["rows"][0]
    assert row["passed"], row["failed_checks"]
    assert row["model"] == "mock-native" and row["trace"] and not row["leak"]
    assert data["summary"]["tokens"] is None and data["summary"]["cost_per_success"] is None
    if row["sample"].get("fault"):
        assert row["errors"]
    if row["sample"].get("template"):
        assert row["preserved"]
    assert all("private" not in step for step in row["trace"])


def test_recovery_graph():
    data = run(RunConfig(split="all", case_id="mcu-motor-interrupt", executor="langgraph"))
    row = data["rows"][0]
    assert (
        row["initial"] == "waiting_for_user" and row["passed"] and data["summary"]["recovery"] == 1
    )


def test_ablations_one_axis():
    outputs = compare(RunConfig(limit=1), "verifier")
    assert len(outputs) == 2
    a, b = outputs
    assert a["rows"][0]["verified"] is None and b["rows"][0]["verified"]
    assert {**a["config"], "verifier": True} == b["config"]
    assert a["summary"]["semantic"] is None and a["summary"]["preservation"] is None
    assert metrics([])["p95"] is None
    with pytest.raises(ValueError):
        checked_labels(a["rows"][0], {"supported": [1]})


def test_create_annotate_rerun(tmp_path):
    app = create_app(tmp_path)
    if not any(route.path == "/api/bench" for route in app.routes):
        mount_bench(app, app.state.tasks)
    with TestClient(app, base_url="http://localhost", headers={"X-LabMate": "workspace"}) as client:
        assert client.post("/api/bench", json={"config": {"provider": "live"}}).status_code == 403
        assert client.get("/api/bench").json()["cases"] >= 100

        def launch(body):
            uid = client.post("/api/bench", json=body).json()["id"]
            deadline = monotonic() + 30
            while monotonic() < deadline:
                record = client.get("/api/bench/" + uid).json()
                if record["status"] != "running":
                    break
                sleep(0.05)
            assert record["status"] == "completed" and record["done"] == 1
            return uid, record["groups"][0]["rows"][0]

        uid, row = launch({"config": {"limit": 1}})
        labels = {
            "supported": [True] * len(row["article"]),
            "hallucinated": [False] * len(row["article"]),
            "mark": "课堂复核",
        }
        path = "/api/bench/" + uid + "/0/" + row["id"]
        assert client.patch(path, json={**labels, "supported": []}).status_code == 400
        assert client.patch(path, json=labels).json()["mark"] == "课堂复核"
        task = client.get("/api/bench/" + uid).json()["groups"][0]
        assert task["summary"]["semantic"] == 1 and task["summary"]["hallucination"] == 0
        new, _ = launch({"config": {**task["config"], "case_id": row["id"]}, "source": uid})
        assert client.get("/api/bench/" + uid).json()["groups"][0]["rows"][0]["regression"] == {
            "run": new,
            "passed": True,
        }
