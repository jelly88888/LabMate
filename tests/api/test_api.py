from .conftest import wait


def test_local(client):
    assert client.get("/api/health").json()["app"] == "LabMate"
    assert (
        client.get("/api/courses", headers={"origin": "https://other.invalid"}).status_code == 403
    )
    assert client.get("/api/health", headers={"host": "example.com"}).status_code == 403
    assert client.post("/api/tasks", headers={"x-labmate": ""}, json={}).status_code == 403
    assert "/api/tasks" in client.get("/openapi.json").json()["paths"]


def test_task(client):
    body = {"course_id": "mcu", "job": "06", "request": "完成实验六"}
    uid = client.post("/api/tasks", json=body).json()["id"]
    assert client.post(f"/api/tasks/{uid}/run", json={"online": True}).status_code == 403
    assert client.post(f"/api/tasks/{uid}/run", json={}).is_success
    row = wait(client, uid)
    assert row["status"] == "waiting_for_user" and row["summary"]["tool_calls"] > 0
    assert client.patch(f"/api/tasks/{uid}", json={"archived": True}).json()["archived"]


def test_boundaries(client):
    assert (
        client.post(
            "/api/tasks", json={"course_id": "ds", "job": "../", "request": "x"}
        ).status_code
        == 422
    )
    assert client.get("/api/tasks/bad").status_code == 404
