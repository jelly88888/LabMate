import time

import pytest
from fastapi.testclient import TestClient

from labmate.api.app import create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(
        create_app(tmp_path), base_url="http://127.0.0.1:8000", headers={"x-labmate": "workspace"}
    ) as client:
        yield client


def wait(client, uid):
    for _ in range(300):
        response = client.get("/api/tasks/" + uid)
        assert response.is_success, response.text
        row = response.json()
        if row["status"] != "running":
            return row
        time.sleep(0.025)
    raise AssertionError("运行超时")
