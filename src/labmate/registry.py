"""每个工具由参数模型和受信任的本地处理函数组成。"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter

from pydantic import ValidationError

from .materials import Catalog
from .models import AgentState, Schema, ToolCall, ToolResult


@dataclass
class Context:
    state: AgentState
    catalog: Catalog


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: type[Schema]
    execute: Callable[[Context, Schema], dict]
    terminal: bool = False

    permission: str = "task"
    timeout: float = 90
    retries: int = 0
    effect: str = "state"

    def contract(self):
        return {
            **self.definition()["function"],
            "output": ToolResult.model_json_schema(),
            "permission": self.permission,
            "timeout": self.timeout,
            "retries": self.retries,
            "effect": self.effect,
        }

    def definition(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters.model_json_schema(),
            },
        }


def _unique(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("重复参数")
    return result


def arguments(raw: str) -> dict:
    if len(raw) > 64000:
        raise ValueError("参数过长")
    value = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError("需要 JSON 对象")
    # 标准 JSON 不允许 NaN / Infinity。也不把异常深的参数树交给日志序列化。
    json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
    pending = [(value, 0)]
    while pending:
        node, depth = pending.pop()
        if depth > 32:
            raise ValueError("参数层级过深")
        if isinstance(node, (dict, list)):
            children = node.values() if isinstance(node, dict) else node
            pending.extend((child, depth + 1) for child in children)
    return value


class Registry:
    def __init__(self):
        self.tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool.name) or tool.name in self.tools:
            raise ValueError("工具名非法或重复")
        self.tools[tool.name] = tool

    def definitions(self) -> list[dict]:
        return [t.definition() for t in self.tools.values()]

    def invoke(self, ctx: Context, call: ToolCall, *, batched: bool = False) -> ToolResult:
        tool = self.tools.get(call.name)
        if not tool:
            return ToolResult(ok=False, error="unknown_tool")
        if tool.permission not in getattr(ctx, "permissions", ("task",)):
            return ToolResult(ok=False, error="permission_denied")
        if batched and tool.terminal:
            return ToolResult(ok=False, error="terminal_requires_separate_turn")
        try:
            params = tool.parameters.model_validate(arguments(call.arguments))
        except ValidationError as exc:
            issues = [
                ".".join(map(str, e["loc"])) + " " + e["type"]
                for e in exc.errors(include_input=False)[:5]
            ]
            return ToolResult(ok=False, error="invalid_parameters: " + ", ".join(issues))
        except (ValueError, RecursionError):
            return ToolResult(ok=False, error="invalid_json")
        try:
            start = perf_counter()
            for attempt in range(1 + (tool.retries if tool.effect == "read" else 0)):
                try:
                    data = tool.execute(ctx, params)
                    if perf_counter() - start > tool.timeout:
                        return ToolResult(ok=False, error="tool_timeout")
                    return ToolResult(ok=True, data=data)
                except (TimeoutError, ConnectionError):
                    if attempt >= tool.retries or perf_counter() - start > tool.timeout:
                        return ToolResult(ok=False, error="tool_timeout")
            return ToolResult(ok=False, error="retry_limit")
        except ToolError as exc:
            return ToolResult(ok=False, error=str(exc))
        except Exception as exc:
            # 解析器的原始异常可能含绝对路径和材料原文，仅返回类别。
            return ToolResult(ok=False, error="tool_failed: " + type(exc).__name__)


class ToolError(Exception):
    """只用于可安全提供给模型的业务错误。"""
