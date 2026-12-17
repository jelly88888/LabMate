"""协议只暴露模型本轮可见的消息和工具。"""

from typing import Protocol

from ..models import Reply


class Provider(Protocol):
    model: str

    def respond(self, messages: list[dict], tools: list[dict]) -> Reply: ...


class ProviderError(Exception):
    """服务异常只保留安全的类型或 HTTP 状态码。"""
