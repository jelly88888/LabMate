import json

import httpx
import pytest

from labmate.actions import registry
from labmate.config import Settings
from labmate.providers import ProviderError
from labmate.providers.diagnostics import diagnose
from labmate.providers.multimodal import MultiProvider, unpack_stream


def test_mock_probe_no_usage():
    report = diagnose()
    assert report["mode"] == "Mock" and set(report["checks"].values()) == {"通过"}
    assert not any(report["token_usage"]) and report["cost"] is None


def test_denied_live():
    with pytest.raises(PermissionError):
        diagnose(Settings())


def test_cost_before_transport():
    p = MultiProvider(
        Settings(model="x", api_key="mock", budget=0.001, input_price=1, output_price=1),
        confirmed=True,
        transport=httpx.MockTransport(lambda r: pytest.fail("未拦截")),
    )
    with pytest.raises(ProviderError, match="budget"):
        p.respond([], [])
    assert not p.requests


def test_stream_pair():
    def part(i, s):
        call = {"index": i, "function": {"arguments": s}}
        if s == "{":
            call.update(id=str(i), function={"name": "read", "arguments": s})
        return "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]}) + "\n\n"

    raw = part(1, "{") + part(0, "{") + part(0, "}") + part(1, "}")
    with pytest.raises(ProviderError):
        unpack_stream(httpx.Response(200, text=raw))
    msg = unpack_stream(httpx.Response(200, text=raw + "data: [DONE]\n"))["choices"][0]["message"]
    assert [c["id"] for c in msg["tool_calls"]] == ["0", "1"]
    assert all(c["function"]["arguments"] == "{}" for c in msg["tool_calls"])


def test_contract():
    spec = registry().tools["read_evidence"].contract()
    assert spec["effect"] == "read" and "ok" in spec["output"]["properties"]
