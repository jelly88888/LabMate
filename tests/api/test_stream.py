import threading

from labmate.session import Session

from .conftest import wait


def test_stream_reconnect_and_resume(client):
    task = client.post(
        "/api/tasks", json={"course_id": "mcu", "job": "06", "request": "核查步骤"}
    ).json()
    uid = task["id"]
    url = f"/api/tasks/{uid}"
    client.post(url + "/run", json={})
    row = wait(client, uid)
    events = client.get(url + "/events").text
    assert "event: settled" in events and "list_materials" in events
    partial = client.get(url + "/events", headers={"last-event-id": "3"}).text
    assert "id: 3\n" not in partial and "id: 4\n" in partial
    assert client.post(url + "/resume", json={"answer": "实测常亮"}).is_success
    updated = wait(client, uid)
    assert len(updated["messages"]) > len(row["messages"]) and updated["id"] == uid


def test_stop_and_exclude_duplicate(client, monkeypatch):
    ready = threading.Event()
    release = threading.Event()
    original = Session.step

    def blocking(self):
        ready.set()
        release.wait(5)
        return original(self)

    monkeypatch.setattr(Session, "step", blocking)
    uid = client.post(
        "/api/tasks", json={"course_id": "ds", "job": "03", "request": "实验"}
    ).json()["id"]
    url = f"/api/tasks/{uid}"
    client.post(url + "/run", json={})
    assert ready.wait(5)
    assert client.post(url + "/run", json={}).status_code == 409
    assert client.post(url + "/cancel", json={}).is_success
    release.set()
    assert wait(client, uid)["status"] == "cancelled"
