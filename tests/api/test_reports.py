from .conftest import wait


def test_revision(client, tmp_path):
    from pathlib import Path
    from shutil import copytree

    copytree(Path("examples/v2/mcu"), tmp_path / "examples/v2/mcu")
    uid = client.post(
        "/api/tasks", json={"course_id": "mcu", "job": "01", "request": "核对程序", "demo": True}
    ).json()["id"]
    base = "/api/tasks/" + uid
    client.post(base + "/run", json={})
    row = wait(client, uid)
    report = client.get(base + "/report").json()
    assert report["markdown"] and report["evidence"], row
    assert report["done"] == row["summary"]["completed_tasks"]
    assert report["evidence"] == client.get(base + "/evidence").json()
    assert any(e["evidence_id"] in report["markdown"] for e in report["evidence"])
    assert client.get(base + "/report?revision=4").status_code == 404
    assert client.post(base + "/resume", json={"answer": "补充实测记录，LED 持续常亮"}).is_success
    wait(client, uid)
    assert 0 in client.get(base + "/report").json()["versions"]
    assert client.get(base + "/report?revision=0").json()["markdown"] == report["markdown"]
    assert client.get(base + "/trace").json()
