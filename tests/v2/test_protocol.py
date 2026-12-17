"""仅检查协议与边界，本文件所有 HTTP 响应都来自测试传输层。"""

import json

import httpx
import pytest
from PIL import Image

from labmate.actions import Workspace, registry
from labmate.config import Settings
from labmate.course import courses
from labmate.domain import SessionState
from labmate.knowledge import Library
from labmate.models import ToolCall
from labmate.providers import ProviderError
from labmate.providers.multimodal import MultiProvider


def provider(handler, json_actions=False):
    cfg = Settings(
        api_key="offline-placeholder",
        base_url="https://service.invalid/v1",
        model="chat",
        embedding_model="embed",
        vision_model="vision",
        max_retries=1,
    )
    return MultiProvider(
        cfg, confirmed=True, json_actions=json_actions, transport=httpx.MockTransport(handler)
    )


def test_retry_and_usage():
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        if len(calls) == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={
                "usage": {"total_tokens": 7},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "z",
                                    "type": "function",
                                    "function": {"name": "list_materials", "arguments": "{}"},
                                }
                            ],
                        }
                    }
                ],
            },
        )

    p = provider(handler)
    result = p.respond([], registry().definitions())
    assert len(calls) == 2 and p.retries == 1 and result.usage == {"total_tokens": 7}
    assert result.calls[0].name == "list_materials" and len(calls[0]["tools"]) == 11


def test_retry_limit():
    p = provider(lambda r: httpx.Response(503))
    with pytest.raises(ProviderError, match="http_503"):
        p.respond([], [])
    assert p.retries == 1


@pytest.mark.parametrize(
    "text", ["garbage", '{"name":"x","arguments":1}', '{"name":"x","arguments":{},"hidden":1}']
)
def test_invalid_json_actions(text):
    p = provider(
        lambda r: httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": text}}]}
        ),
        True,
    )
    with pytest.raises(ProviderError, match="invalid_json_action"):
        p.respond([{"role": "system", "content": "test"}], [])


def test_json_compatibility():
    p = provider(
        lambda r: httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"name":"list_materials","arguments":{}}',
                        }
                    }
                ]
            },
        ),
        True,
    )
    assert p.respond([{"role": "system", "content": "test"}], []).calls[0].name == "list_materials"


def test_embedding_rrf_cache_and_fallback(tmp_path):
    folder = tmp_path / "courses" / "mcu" / "jobs" / "01"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("甲", encoding="utf8")
    (folder / "b.txt").write_text("乙", encoding="utf8")
    lib = Library(tmp_path, courses()["mcu"], "01")
    calls = []

    def handler(req):
        assert req.url.path == "/v1/embeddings"
        texts = json.loads(req.content)["input"]
        calls.append(texts)
        # 固定向量仅作排名算法的测试夹具。
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": i, "embedding": [0, 1] if t == "甲" else [1, 0]}
                    for i, t in enumerate(texts)
                ]
            },
        )

    lib.embedder = provider(handler)
    assert lib.search("无词项重叠", 1)[0].content == "乙" and lib.mode == "hybrid_rrf"
    lib.search("无词项重叠")
    assert list(map(len, calls)) == [2, 1, 1]
    lib.embedder = provider(lambda r: httpx.Response(401))
    assert lib.search("甲", 1)[0].content == "甲" and lib.mode == "bm25" and lib.warning


def test_visual_opt_in(tmp_path):
    folder = tmp_path / "courses" / "mcu" / "jobs" / "01"
    folder.mkdir(parents=True)
    Image.new("RGB", (20, 10), "blue").save(folder / "模拟色块.png")
    lib = Library(tmp_path, courses()["mcu"], "01")
    doc = next(iter(lib.docs))
    state = SessionState(
        task_id="test", course_id="mcu", experiment_id="01", user_request="读取", demo=False
    )
    ctx = Workspace(state, lib)
    call = ToolCall(id="i", name="inspect_image", arguments=json.dumps({"document_id": doc}))
    assert registry().invoke(ctx, call).data["analysis"] == "vision_not_enabled"
    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append(body["model"])
        assert body["messages"][1]["content"][1]["image_url"]["url"].startswith(
            "data:image/jpeg;base64,"
        )
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "协议测试描述"}}]}
        )

    ctx.vision = provider(handler)
    res = registry().invoke(ctx, call)
    assert res.ok and calls == ["vision"]
    assert res.data["evidence"][-1]["source_type"] == "model_inference"
    assert "base64" not in state.model_dump_json()
