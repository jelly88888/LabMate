import json
import os
import subprocess
import sys

import httpx
import pytest

from labmate.config import Settings
from labmate.providers import ProviderError
from labmate.training.bailian import MODELS, URL, Quota, Teacher


def test_module_cli_reaches_quota(tmp_path):
    """真实 -m 入口必须进入额度检查，1 token 保证请求在本地被拒。"""
    result = subprocess.run(
        [sys.executable, "-m", "labmate.training.bailian", "--confirm-free-only", "--tokens", "1"],
        cwd=tmp_path,
        env={**os.environ, "DASHSCOPE_API_KEY": "fixture"},
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert b"token_limit" in result.stdout


def config(role="primary"):
    return Settings(
        api_key="fixture", model=MODELS[role], base_url=URL, max_retries=0, max_output=128
    )


def test_per_model_and_settlement(tmp_path):
    def respond(req):
        assert str(req.url) == URL + "/chat/completions"
        assert json.loads(req.content)["enable_thinking"] is False
        return httpx.Response(200, json={"usage": {"total_tokens": 34}})

    q = Quota(tmp_path)
    p = Teacher(config(), q, httpx.MockTransport(respond))
    p.post("chat/completions", {"model": p.model})
    assert q.reserved == 34
    fresh = Quota(tmp_path, 1000000)
    with pytest.raises(ProviderError):
        fresh.debit(p.model, 999999)
    Quota(tmp_path, 1000000).debit(MODELS["secondary"], 999999)


def test_no_network_after_cutoff(tmp_path):
    p = Teacher(
        config(), Quota(tmp_path, 1), httpx.MockTransport(lambda req: pytest.fail("不应发出"))
    )
    with pytest.raises(ProviderError):
        p.post("chat/completions", {"model": p.model})
    assert not p.requests
    with pytest.raises(PermissionError):
        Teacher(Settings(), Quota(tmp_path))


def test_unknown_usage_blocks_next(tmp_path):
    p = Teacher(
        config(), Quota(tmp_path), httpx.MockTransport(lambda req: httpx.Response(200, json={}))
    )
    p.post("chat/completions", {"model": p.model})
    with pytest.raises(ProviderError):
        p.post("chat/completions", {"model": p.model})
    assert len(p.requests) == 1


def test_remaining_respects_prior_reservations(tmp_path):
    model = MODELS["secondary"]
    q = Quota(tmp_path, 1000000)
    q.debit(model, 951000)
    fresh = Quota(tmp_path, 800000)
    assert fresh.remaining(model) == 49000
    assert fresh.remaining(MODELS["previous"]) == 800000
    with pytest.raises(ProviderError):
        fresh.debit(model, 49001)
