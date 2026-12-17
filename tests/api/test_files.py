import pytest


def upload(c, name="讲义.txt", raw=b"STM32 timer", category="课件", job="06"):
    return c.post(
        "/api/materials/upload",
        data={"course_id": "mcu", "job": job, "category": category},
        files={"file": (name, raw)},
    )


def test_upload_and_isolation(client):
    row = upload(client).json()
    assert row["scope"] == "课程"
    assert upload(client).json()["duplicate"]
    other = upload(client, raw=b"new version").json()
    assert other["renamed"] and other["stored"] != row["stored"]
    for cid, count in [("mcu", 2), ("ds", 0)]:
        assert len(client.get("/api/materials", params={"course_id": cid}).json()) == count
    assert (
        client.post("/api/knowledge/search", json={"course_id": "mcu", "query": "STM32"}).json()[
            "items"
        ][0]["score"]
        > 0
    )
    assert client.patch(
        "/api/materials/" + row["id"], json={"category": "实验指导书", "job": "06"}
    ).is_success
    assert len(client.get("/api/materials?course_id=mcu").json()) == 1
    assert client.delete("/api/materials/" + other["id"]).is_success
    assert not client.get("/api/materials?course_id=mcu").json()


@pytest.mark.parametrize(
    "name", ["../report.md", "x.exe", ".env", "aux.py", "报告.pdf", "fake.png", "x\\y.txt"]
)
def test_reject_upload(client, name):
    assert upload(client, name).status_code in [415, 422]


def test_course_yaml(client, tmp_path):
    course = client.post("/api/courses", json={"course_id": "test", "name": "生物仪器"}).json()
    assert course["name"] == "生物仪器"
    assert (tmp_path / "private/configs/test.yaml").exists()
    updated = client.patch(
        "/api/courses/test", json={"sections": ["实验方法", "讨论"], "rules": ["区分实测"]}
    ).json()
    assert updated["sections"] == ["实验方法", "讨论"]
    assert client.patch("/api/courses/test", json={"archived": True}).json()["archived"]
    assert (
        client.post(
            "/api/tasks", json={"course_id": "test", "job": "01", "request": "报告"}
        ).status_code
        == 409
    )
