from fastapi.testclient import TestClient

from labmate.api.app import create_app

from .conftest import wait


def test_restart_then_continue(tmp_path):
    def new_client():
        return TestClient(
            create_app(tmp_path), base_url="http://localhost", headers={"x-labmate": "workspace"}
        )

    with new_client() as old:
        uid = old.post(
            "/api/tasks", json={"course_id": "mcu", "job": "06", "request": "核对"}
        ).json()["id"]
        url = "/api/tasks/" + uid
        old.post(url + "/run", json={})
        assert wait(old, uid)["status"] == "waiting_for_user"
    with new_client() as new:
        assert new.get(url).json()["trace"]
        new.post(url + "/resume", json={"answer": "我观察到 LED 常亮。"})
        assert wait(new, uid)["summary"]["revision"] == 1


def test_no_secret_echo(client):
    value = "local-only-synthetic-value"
    client.patch("/api/settings", json={"api_key": value, "model": "example"})
    body = {"course_id": "mcu", "job": "08", "request": "意外粘贴 " + value}
    row = client.post("/api/tasks", json=body)
    assert value not in row.text and "[REDACTED]" in row.text
    assert value not in client.get("/api/tasks").text
    assert value not in client.get("/api/settings").text


def test_parallel_snapshot_readers(client, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from shutil import copytree

    copytree(Path("examples/v2/mcu"), tmp_path / "examples/v2/mcu")
    uid = client.post(
        "/api/tasks", json={"course_id": "mcu", "job": "01", "demo": True, "request": "核对"}
    ).json()["id"]
    base = "/api/tasks/" + uid

    def read(suffix):
        for _ in range(15):
            response = client.get(base + suffix)
            assert response.is_success, response.text
            row = response.json()
            if suffix == "/report" and row["markdown"]:
                assert row["evidence"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        for answer in ("", "实测 LED 持续常亮。"):
            assert client.post(base + "/resume", json={"answer": answer}).is_success
            list(pool.map(read, ["", "/report", "/trace"]))
            assert wait(client, uid)["status"] == "waiting_for_user"
