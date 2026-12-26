"""逐轮持久化。state.json 最后提交，其他视图可从状态重新生成。"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from time import perf_counter, sleep
from uuid import uuid4

from . import __version__
from .course import safe_dir
from .domain import SessionState
from .draft import markdown
from .materials import is_link
from .storage import RunStore, plain

# 同一进程的 API 与后台执行器共享快照临界区。锁数量有界，避免每个历史任务常驻内存。
_SNAPSHOT_LOCKS = tuple(RLock() for _ in range(64))


def snapshot_lock(uid: str):
    return _SNAPSHOT_LOCKS[hash(uid) % len(_SNAPSHOT_LOCKS)]


def directory(root: Path, identifier: str):
    if not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise ValueError("任务编号非法")
    return safe_dir(root, "runs", identifier)


def restore(root, identifier):
    path = directory(root, identifier) / "state.json"
    if is_link(path) or path.stat().st_nlink != 1:
        raise ValueError("不能从链接恢复")
    s = SessionState.model_validate_json(path.read_bytes())
    if s.task_id != identifier:
        raise ValueError("任务标识与保存目录不符")
    return s


class Journal(RunStore):
    def __init__(self, root, s, model, secret, course, resume=False):
        self.path = directory(root, s.task_id)
        self.model = model
        self._secret = secret
        self._redact = None
        self.course = course
        self.trace = []
        self.request_id = uuid4().hex
        self.parent = None
        self.publish = None
        self.path.mkdir(parents=True, exist_ok=resume)
        if resume:
            previous = self.path / "trace.json"
            if is_link(previous):
                raise ValueError("不能从链接恢复轨迹")
            self.trace = json.loads(previous.read_text("utf8"))
            # 保留先前版本用于本地回看或恢复审计。
            old = (self.path / "state.json").read_text("utf8")
            revision = f"revision-{s.revision}-{uuid4().hex[:8]}"
            self.write(revision + ".json", old)
            report = self.path / "review.md"
            if report.is_file() and not is_link(report) and report.stat().st_nlink == 1:
                self.write(revision + ".md", report.read_text("utf8"))

    def write(self, name, text):
        target = self.path / name
        tmp = self.path / (uuid4().hex + ".tmp")
        if target.is_symlink() or (
            target.exists() and (is_link(target) or target.stat().st_nlink != 1)
        ):
            raise ValueError("拒绝向链接写入")
        with tmp.open("x", encoding="utf8") as out:
            out.write(text)
        # Windows 上浏览器并发读取快照时，短暂的共享冲突可能阻止原子替换。
        for attempt in range(8):
            try:
                tmp.replace(target)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                sleep(0.01 * (attempt + 1))

    def event(self, state, event, started, **fields):
        data = (fields.get("tool_result") or {}).get("data") or {}
        refs = [e["evidence_id"] for e in data.get("evidence", []) if "evidence_id" in e]
        refs += data.get("valid_ids", [])
        args = fields.get("tool_arguments")
        details = {
            k: len(data[k])
            for k in ("documents", "evidence", "requirements", "conflicts", "draft", "valid_ids")
            if k in data
        }
        for key in ("spacing_hz", "functions", "parse_status", "question", "analysis", "warning"):
            if key in data:
                details[key] = data[key]
        span = uuid4().hex[:16]
        if event == "model":
            self.parent = span
        self.trace.append(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "task_id": state.task_id,
                "event": event,
                "trace_id": self.request_id,
                "request_id": self.request_id,
                "session_id": state.task_id,
                "span_id": span,
                "parent_span": self.parent if event == "tool" else None,
                "retry": state.retries,
                "parallel": fields.get("parallel", False),
                "context": dict(state.context_info) if event == "context" else None,
                "step": state.current_step,
                "revision": state.revision,
                "model": self.model,
                "prompt_version": state.prompt_version,
                "executor": state.executor,
                "state": state.status.value,
                "status": fields.get("status", state.status.value),
                "tool_name": fields.get("tool_name"),
                "tool_call_id": fields.get("tool_call_id"),
                "tool_arguments": self.safe_json(args)[:450] if args is not None else None,
                "tool_result": {
                    "details": details,
                    "fields": list(data),
                    "items": len(refs),
                    "mode": data.get("mode"),
                }
                if data
                else None,
                "evidence_ids": refs,
                "execution_time": round(perf_counter() - started, 6),
                "token_usage": fields.get("token_usage"),
                "error": fields.get("error"),
                "action": fields.get("action"),
                "context_chars": fields.get("context_chars"),
            }
        )

        if self.publish:
            self.publish(self.trace[-1])

    def save(self, s):
        with snapshot_lock(s.task_id):
            self._save_snapshot(s)

    def _save_snapshot(self, s):
        state = s.model_dump(mode="json")
        summary = {
            "task_id": s.task_id,
            "version": __version__,
            "course_id": s.course_id,
            "experiment_id": s.experiment_id,
            "simulation": s.demo,
            "total_tasks": len(s.task_requirements),
            "completed_tasks": len(s.completed_requirements),
            "missing_tasks": sum(
                r.status in {"部分完成", "缺少材料", "尚未处理"} for r in s.task_requirements
            ),
            "conflicts": len(s.conflicts),
            "tool_calls": len(s.tool_history),
            "steps": s.current_step,
            "elapsed_seconds": round(s.elapsed, 6),
            "token_usage": None if s.usage_unknown else s.token_usage,
            "model": self.model,
            "request_count": s.request_count,
            "failed_requests": s.failed_requests,
            "retries": s.retries,
            "retrieval_mode": s.retrieval_mode,
            "prompt_version": s.prompt_version,
            "executor": s.executor,
            "strategy": s.strategy,
            "cost": s.cost,
            "status": s.status.value,
            "revision": s.revision,
            "citations_validated": s.cited,
        }
        output = {
            "task": {
                k: state[k]
                for k in (
                    "task_id",
                    "course_id",
                    "experiment_id",
                    "user_request",
                    "demo",
                    "mode",
                    "manifest",
                )
            },
            "plan": s.plan,
            "requirements": state["task_requirements"],
            "conflicts": state["conflicts"],
            "trace": self.trace,
            "evidence": list(state["evidence"].values()),
            "run_summary": summary,
        }
        for name, value in output.items():
            self.write(name + ".json", self.safe_json(value, 2))
        table = [
            "# 要求覆盖情况",
            "",
            "> 按证据类型和已知冲突判断，语义充分性需人工复核。",
            "",
            "|编号|要求|状态|证据|待补充或确认|",
            "|---|---|---|---|---|",
        ]
        for r in s.task_requirements:
            cells = [
                r.requirement_id,
                r.description,
                r.status,
                " ".join(r.linked_evidence),
                r.missing_reason,
            ]
            table.append("|" + "|".join(plain(c).replace("|", r"\|") for c in cells) + "|")
        self.write("coverage.md", self.clean("\n".join(table) + "\n"))
        self.write("review.md", self.clean(markdown(s, self.course)))
        self.write("state.json", self.safe_json(state, 2))
