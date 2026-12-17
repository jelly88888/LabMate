"""直接使用 Chat Completions 的原生 tools/tool_calls 字段。"""

import httpx
from pydantic import ValidationError

from ..config import Settings
from ..models import Reply, ToolCall
from . import ProviderError


def parse_response(payload: dict) -> Reply:
    try:
        choice = payload["choices"][0]
        msg = choice["message"]
        if (
            msg.get("role") != "assistant"
            or choice.get("finish_reason") in {"length", "content_filter"}
            or not isinstance(msg.get("tool_calls", []), list)
        ):
            raise ValueError
        calls = []
        for item in msg.get("tool_calls", []):
            if item["type"] != "function":
                raise ValueError
            fn = item["function"]
            calls.append(ToolCall(id=item["id"], name=fn["name"], arguments=fn["arguments"]))
        # 严格选取协议字段。忽略 reasoning_content、分析、响应头及服务商扩展。
        usage = payload.get("usage") or {}
        known = {
            key: usage[key]
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if type(usage.get(key)) is int and usage[key] >= 0
        }
        return Reply(content=msg.get("content"), calls=calls, usage=known or None)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, ValidationError):
        raise ProviderError("malformed_response") from None


class OpenAIProvider:
    def __init__(
        self,
        settings: Settings,
        *,
        confirmed: bool = False,
        transport: httpx.BaseTransport | None = None,
    ):
        if not confirmed:
            raise PermissionError("在线模式必须先得到明确同意")
        self._url = settings.endpoint()
        self._settings = settings
        self._transport = transport
        self.model = settings.model

    def redact(self, text: str) -> str:
        return text.replace(self._settings.api_key.get_secret_value(), "[REDACTED]")

    def respond(self, messages: list[dict], tools: list[dict]) -> Reply:
        body = {
            "model": self.model,
            "temperature": self._settings.temperature,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
        }
        try:
            with httpx.Client(
                timeout=self._settings.timeout, transport=self._transport, follow_redirects=False
            ) as client:
                response = client.post(
                    self._url,
                    json=body,
                    headers={
                        "Authorization": "Bearer " + self._settings.api_key.get_secret_value(),
                    },
                )
                response.raise_for_status()
                return parse_response(response.json())
        except httpx.HTTPStatusError as exc:
            raise ProviderError(f"http_{exc.response.status_code}") from None
        except httpx.TimeoutException:
            raise ProviderError("timeout") from None
        except httpx.HTTPError:
            raise ProviderError("transport_error") from None
        except ValueError:
            raise ProviderError("invalid_response_json") from None
