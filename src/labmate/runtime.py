"""一轮 = 一次模型请求及其返回的整批调用。模型只做决策，执行权在这里。"""

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path
from time import perf_counter

from .materials import Catalog
from .models import AgentState, Record, Reply, Status, ToolCall, ToolResult
from .prompt import initial_messages
from .providers import Provider, ProviderError
from .registry import Context, Registry, arguments
from .storage import RunStore
from .tools import default_registry


class Runtime:
    def __init__(
        self,
        catalog: Catalog,
        goal: str,
        provider: Provider,
        *,
        runs: Path = Path("runs"),
        max_steps: int = 12,
        registry: Registry | None = None,
        task_type: str = "review",
        secret: str = "",
    ):
        if not goal.strip() or not 1 <= max_steps <= 100:
            raise ValueError("目标不能为空，轮数范围为 1 至 100")
        if any(runs.resolve().is_relative_to(p) for p in catalog.roots.values()):
            raise ValueError("输出目录不能位于已授权的材料目录内")
        self.provider = provider
        self.registry = registry or default_registry()
        self.max_steps = max_steps
        self.state = AgentState(
            course_id=catalog.course_id,
            user_goal=goal,
            available_files=list(catalog.files.values()),
            task_type=task_type,
        )
        self.ctx = Context(self.state, catalog)
        self.store = RunStore(
            runs, self.state, provider.model, secret, getattr(provider, "redact", None)
        )
        self._counts: Counter = Counter()
        self.state.messages = initial_messages(self.state)
        self.state.messages[-1]["content"] = self.store.clean(goal)
        self.store.event(self.state, "init", perf_counter())
        self.store.save(self.state)

    def run(self) -> AgentState:
        while self.state.task_status in {Status.PENDING, Status.RUNNING}:
            self.step()
        return self.state

    def model_messages(self) -> list[dict]:
        """允许有预算约束的会话提供压缩视图，保留原始审计历史。"""
        return deepcopy(self.state.messages)

    def answer(self, text: str) -> None:
        s = self.state
        if s.task_status != Status.WAITING or not text.strip():
            raise ValueError("需在等待状态提供非空答复")
        s.messages.append({"role": "user", "content": self.store.clean(text)})
        s.pending_question = None
        s.task_status = Status.RUNNING
        self._counts.clear()
        self.store.event(s, "user_answer", perf_counter())
        self.store.save(s)

    def _finish_step(self, started: float) -> AgentState:
        s = self.state
        if s.task_status == Status.RUNNING and s.current_step >= self.max_steps:
            s.task_status = Status.LIMIT
            s.errors.append("max_steps")
        self.store.event(
            s,
            "checkpoint",
            started,
            error=s.errors[-1] if s.task_status in {Status.LIMIT, Status.FAILED} else None,
        )
        self.store.save(s)
        return s

    def step(self) -> AgentState:
        s = self.state
        started = perf_counter()
        if s.task_status not in {Status.PENDING, Status.RUNNING}:
            return s
        s.task_status = Status.RUNNING
        if s.current_step >= self.max_steps:
            return self._finish_step(started)
        s.current_step += 1
        usage = None
        try:
            reply = self.provider.respond(self.model_messages(), self.registry.definitions())
            if isinstance(reply, Reply):
                usage = reply.usage
            if not isinstance(reply, Reply) or not reply.calls:
                raise ProviderError("expected_native_tool_calls")
        except Exception as exc:
            s.task_status = Status.FAILED
            error = str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
            s.errors.append(error)
            self.store.event(s, "model", started, error=error, token_usage=usage)
            return self._finish_step(started)

        self.store.event(s, "model", started, token_usage=reply.usage, call_count=len(reply.calls))
        # 无需自由文本来驱动工作流，避免持久化模型的分析性旁白。
        s.messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [call.wire() for call in reply.calls],
            }
        )
        self.batch(reply.calls)
        return self._finish_step(started)

    def batch(self, calls):
        for call in calls:
            self._execute(call, batched=len(calls) > 1)

    def _execute(self, call: ToolCall, batched: bool, prepared=None) -> None:
        s = self.state
        started = perf_counter()
        try:
            args = arguments(call.arguments)
            canonical = json.dumps(args, sort_keys=True, ensure_ascii=False)
        except (ValueError, RecursionError):
            args, canonical = call.arguments, call.arguments
        fingerprint = (call.name, canonical)
        self._counts[fingerprint] += 1
        if s.task_status == Status.FAILED:
            result = ToolResult(ok=False, error="batch_cancelled")
        elif self._counts[fingerprint] > 2:
            result = ToolResult(ok=False, error="repeated_action")
            s.task_status = Status.FAILED
        else:
            if prepared is not None:
                result, started = prepared.result()
                if result.ok:
                    self.ctx.collect(
                        [self.ctx.library.parts[e["evidence_id"]] for e in result.data["evidence"]]
                    )
                    marker = f"{args['document_id']}:{args.get('offset', 0)}"
                    if marker not in s.reviewed:
                        s.reviewed.append(marker)
            else:
                result = self.registry.invoke(self.ctx, call, batched=batched)
        if not result.ok:
            s.errors.append(result.error or "tool_error")
        # 即使被拒绝或取消，每个调用都必须有且仅有一个匹配的 tool 消息。
        s.messages.append(
            {
                "role": "tool",
                "tool_call_id": call.id,
                "content": self.store.safe_json(result.model_dump(mode="json")),
            }
        )
        s.tool_history.append(
            Record(
                step=s.current_step,
                tool_call_id=call.id,
                name=call.name,
                arguments=call.arguments,
                result=result,
            )
        )
        self.store.event(
            s,
            "tool",
            started,
            tool_call_id=call.id,
            tool_name=call.name,
            parallel=prepared is not None,
            tool_arguments=args,
            tool_result=result.model_dump(mode="json"),
            status="ok" if result.ok else "error",
            error=result.error,
        )
