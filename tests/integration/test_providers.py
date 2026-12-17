import json
import sys

import httpx
import pytest
from conftest import make, submit

from labmate import cli
from labmate.config import Settings
from labmate.materials import Catalog
from labmate.models import Status
from labmate.providers import ProviderError
from labmate.providers.openai import OpenAIProvider, parse_response
from labmate.runtime import Runtime
from labmate.storage import read_trace


def config():
    return Settings(
        api_key="local-test-placeholder", model="demo-model", base_url="https://example.invalid/v1"
    )


def test_no_consent():
    with pytest.raises(PermissionError):
        OpenAIProvider(config())


def test_native_http_contract_without_network(task, tmp_path):
    requests = []

    def handle(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer local-test-placeholder"
        body = json.loads(request.content)
        requests.append(body)
        assert all(item["type"] == "function" for item in body["tools"])
        assert body["tool_choice"] == "auto" and body["model"] == "demo-model"
        if len(requests) == 1:
            calls = [make("read_text", "x", file_id="F0001"), make("list_files", "y")]
        else:
            assert [m["tool_call_id"] for m in body["messages"][-2:]] == ["x", "y"]
            assert body["messages"][-3]["tool_calls"][0]["function"]["name"] == "read_text"
            calls = [submit()]
        msg = {
            "role": "assistant",
            "content": "不保存旁白",
            "reasoning_content": "不保存内部字段",
            "tool_calls": [c.wire() for c in calls],
        }
        return httpx.Response(
            200, json={"choices": [{"message": msg}], "usage": {"total_tokens": 42}}
        )

    provider = OpenAIProvider(config(), confirmed=True, transport=httpx.MockTransport(handle))
    rt = Runtime(Catalog(task, "CS"), "检查", provider, runs=tmp_path / "runs")
    assert rt.run().task_status == Status.COMPLETED
    assert len(requests) == 2
    trace = read_trace(tmp_path / "runs", rt.state.task_id)
    assert [r["token_usage"] for r in trace if r["event"] == "model"] == [{"total_tokens": 42}] * 2
    for path in rt.store.path.iterdir():
        text = path.read_text(encoding="utf-8")
        assert "不保存" not in text and "local-test-placeholder" not in text


def test_http_error_body_hidden():
    transport = httpx.MockTransport(lambda _: httpx.Response(401, text="sensitive"))
    provider = OpenAIProvider(config(), confirmed=True, transport=transport)
    with pytest.raises(ProviderError, match="^http_401$"):
        provider.respond([], [])


def test_duplicate_call_ids_rejected():
    call = make("list_files").wire()
    with pytest.raises(ProviderError):
        parse_response(
            {"choices": [{"message": {"role": "assistant", "tool_calls": [call, call]}}]}
        )


@pytest.mark.parametrize(
    "payload", [{}, {"choices": []}, {"choices": [{"message": {"role": "user"}}]}]
)
def test_malformed_response(payload):
    with pytest.raises(ProviderError):
        parse_response(payload)


def test_cli_cancel_before_provider(task, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.Settings, "load", config)
    monkeypatch.setattr(cli, "OpenAIProvider", lambda *a, **kw: pytest.fail("不得启动在线调用"))
    monkeypatch.setattr("builtins.input", lambda _: "no")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "labmate",
            "--mode",
            "online",
            "--course",
            "cs",
            "--task-dir",
            str(task),
            "--goal",
            "检查",
        ],
    )
    assert cli.main() == 2 and not (tmp_path / "runs").exists()


def test_cli_step_and_trace(task, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("builtins.input", lambda _: "q")
    monkeypatch.setattr(
        sys,
        "argv",
        ["labmate", "--step", "--course", "cs", "--task-dir", str(task), "--goal", "检查"],
    )
    assert cli.main() == 2
    task_id = next((tmp_path / "runs").iterdir()).name
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["labmate", "--trace", task_id])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["event"] == "init"


def test_config_priority(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("LABMATE_MAX_STEPS=4\nLABMATE_MODEL=example\n", encoding="utf-8")
    monkeypatch.setenv("LABMATE_MAX_STEPS", "7")
    monkeypatch.delenv("LABMATE_MODEL", raising=False)
    settings = Settings.load(env)
    assert settings.max_steps == 7 and settings.model == "example"
