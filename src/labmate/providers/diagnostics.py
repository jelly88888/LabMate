"""同一组能力探测可运行于隔离的模拟传输或用户明确批准的合成请求。"""

import io
import json

import httpx
from PIL import Image

from ..config import Settings
from . import ProviderError
from .multimodal import MultiProvider
from .openai import parse_response


def fixture(req):
    body = json.loads(req.content)
    if "input" in body:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]})
    if "documents" in body:
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 1.0}]})
    msg = {"role": "assistant", "content": "红色"}
    if "tools" in body:
        msg["tool_calls"] = [
            {
                "type": "function",
                "id": str(i),
                "function": {"name": "read", "arguments": json.dumps({"id": i})},
            }
            for i in range(1, 3 if body["parallel_tool_calls"] else 2)
        ]
    if "response_format" in body:
        msg["content"] = (
            '{"value":2}'
            if "json_schema" in body["response_format"]
            else '{"supported":[true],"hallucinated":[false]}'
        )
    if body.get("stream"):
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"红色"}}]}\n\ndata: [DONE]\n\n'
        )
    return httpx.Response(200, json={"choices": [{"message": msg}]})


def diagnose(cfg=None, *, confirmed=False):
    live = cfg is not None
    if live and (not confirmed or not cfg.budget or not cfg.input_price or not cfg.output_price):
        raise PermissionError("在线探测需要确认、正预算和单价")
    cfg = cfg or Settings(
        api_key="mock",
        model="mock",
        base_url="http://localhost",
        vision_model="mock",
        embedding_model="mock",
        evaluation_model="mock",
        reranker_model="mock",
    )
    p = MultiProvider(
        cfg.model_copy(update={"max_output": min(cfg.max_output, 256), "max_retries": 0}),
        confirmed=True,
        transport=None if live else httpx.MockTransport(fixture),
    )
    checks = {}

    def chat(text, **opts):
        return parse_response(
            p.post(
                "chat/completions",
                {"model": p.model, "messages": [{"role": "user", "content": text}], **opts},
            )
        )

    def calls(n):
        reply = chat(
            f"分别调用 read 读取编号 1 到 {n}，一次返回全部调用。",
            parallel_tool_calls=n > 1,
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "read",
                        "description": "按编号读取",
                        "parameters": {
                            "type": "object",
                            "properties": {"id": {"type": "integer"}},
                            "required": ["id"],
                        },
                    },
                }
            ],
        )
        return len(reply.calls) == n and {
            json.loads(c.arguments)["id"] for c in reply.calls if c.name == "read"
        } == set(range(1, n + 1))

    def malformed():
        try:
            parse_response({"choices": []})
        except ProviderError:
            return True
        return False

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "red").save(buf, "JPEG")
    for name, probe in {
        "连接与文本": lambda: bool(chat("回复你好").content),
        "原生工具": lambda: calls(1),
        "并行调用": lambda: calls(2),
        "结构化": lambda: (
            json.loads(
                chat(
                    "输出 value 等于 2 的对象",
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "math",
                            "schema": {
                                "type": "object",
                                "properties": {"value": {"type": "integer"}},
                                "required": ["value"],
                                "additionalProperties": False,
                            },
                        },
                    },
                ).content
            )
            == {"value": 2}
        ),
        "流式": lambda: bool(chat("回复你好", stream=True).content),
        "视觉": lambda: "红" in p.inspect_many([buf.getvalue()], "用中文回答主要颜色。"),
        "向量": lambda: bool(p.embed(["合成实验"])[0]),
        "重排": lambda: p.rerank("LED", ["LED 实验"])[0]["index"] == 0,
        "评审": lambda: p.judge([{"句子": "灯亮", "依据": "灯亮"}])["supported"] == [True],
        "异常解析（本地）": malformed,
    }.items():
        try:
            checks[name] = "通过" if probe() else "返回不符合预期"
        except ProviderError as e:
            checks[name] = str(e)
        except Exception:
            checks[name] = "响应不兼容"
    return {
        "mode": "Live LLM" if live else "Mock",
        "checks": checks,
        "requests": len(p.requests),
        "token_usage": [q["usage"] for q in p.requests],
        "cost": p.cost if all(q.get("cost") is not None for q in p.requests) else None,
    }
