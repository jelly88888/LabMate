import httpx

from .conftest import wait


def configure(client):
    data = {
        "base_url": "https://service.invalid/v1",
        "model": "example",
        "embedding_model": "vector",
        "api_key": "sample-local-test-only",
    }
    result = client.patch("/api/settings", json=data)
    assert result.is_success and result.json()["has_key"] and data["api_key"] not in result.text
    assert data["api_key"] not in client.get("/api/settings").text


def test_change_endpoint_and_probe(client, monkeypatch):
    configure(client)
    assert (
        client.patch("/api/settings", json={"base_url": "https://else.invalid/v1"}).status_code
        == 422
    )
    url = "/api/settings/test-connection"
    assert client.post(url, json={"authorization": "fake"}).status_code == 403
    permit = client.post("/api/settings/authorization", json={}).json()["authorization"]

    def fake(url, **kwargs):
        assert url == "https://service.invalid/v1/models"
        return httpx.Response(
            200, json={"data": [{"id": "example"}]}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx, "get", fake)
    assert client.post(url, json={"authorization": permit}).json() == {"listed": True}
    assert client.post(url, json={"authorization": permit}).status_code == 403
    assert not client.patch("/api/settings", json={"clear_key": True}).json()["has_key"]


def test_permit_scope(client, tmp_path, monkeypatch):
    configure(client)
    uid = client.post(
        "/api/tasks", json={"course_id": "mcu", "job": "06", "request": "核查"}
    ).json()["id"]
    url = "/api/tasks/" + uid
    body = {"online": True}

    def permit():
        return client.post(url + "/authorization", json=body).json()["authorization"]

    token = permit()
    (tmp_path / "courses/mcu/jobs/06/new.txt").write_text("added")
    assert client.post(url + "/run", json={**body, "authorization": token}).status_code == 403
    assert (
        client.post(
            url + "/run", json={**body, "answer": "different", "authorization": permit()}
        ).status_code
        == 403
    )
    from labmate.providers import ProviderError
    from labmate.providers.multimodal import MultiProvider

    def fail(*args):
        raise ProviderError("offline_test")

    monkeypatch.setattr(MultiProvider, "respond", fail)
    assert client.post(url + "/run", json={**body, "authorization": permit()}).is_success
    assert wait(client, uid)["summary"]["model"] == "example"


def test_search_requires_specific_permit(client, tmp_path, monkeypatch):
    from labmate.providers.multimodal import MultiProvider

    configure(client)
    folder = tmp_path / "courses/mcu/knowledge"
    folder.mkdir(parents=True)
    (folder / "example.txt").write_text("timers")
    monkeypatch.setattr(MultiProvider, "embed", lambda self, texts: [[1.0, 0.0] for _ in texts])
    params = {"query": "timers", "mode": "embedding", "course_id": "mcu"}
    auth = client.post("/api/knowledge/authorization", json=params).json()
    result = client.post(
        "/api/knowledge/search", json={**params, "authorization": auth["authorization"]}
    ).json()
    assert result["mode"] == "embedding" and result["items"][0]["score"] == 1.0


def test_evaluations(client):
    base = "/api/evaluations"
    assert len(client.get(base).json()) == 2
    uid = client.post(base + "/run", json={}).json()["id"]
    result = client.get(base + "/" + uid).json()
    assert result["summary"]["cases"] == 15
    assert result["rows"][0]["sample"]["materials"]
    assert any(r["tool_name"] for r in result["rows"][0]["trace"])
    assert result["summary"]["token_usage"] is None
