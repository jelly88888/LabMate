"""按任务隔离本地轨迹、快照和 Markdown 核查报告。"""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from .materials import is_link
from .models import AgentState
from .prompt import VERSION

VERDICTS = {
    "consistent": "一致",
    "inconsistent": "不一致",
    "insufficient": "材料不足",
    "conflict": "参数冲突",
}
CATEGORIES = {
    "observation": "观察记录",
    "expected": "程序预期",
    "theory": "理论知识",
    "inference": "推断与分析",
    "unconfirmed": "尚未确认",
}


def plain(text: str) -> str:
    """避免材料中的 HTML 或远程图片在打开 Markdown 时被渲染。"""
    return re.sub(r"([\\\[\]<>!])", r"\\\1", " ".join(text.splitlines()))


def report(state: AgentState, model: str) -> str:
    result = state.final_result
    if not result:
        raise ValueError("没有通过校验的报告")
    lines = [
        "# 实验材料核查报告",
        "",
        f"课程 {state.course_id}　模型 {plain(model)}　任务 {state.task_id}",
    ]
    if model.startswith("mock"):
        lines += ["", "> 离线模拟，仅用于软件验证，不代表真实模型判断或实测实验。"]
    lines += ["", f"**核查结论　{VERDICTS[result.verdict]}**", "", "## 教师要求", ""]
    cited = set()

    def bullet(label, claim):
        cited.update(claim.evidence_ids)
        refs = " ".join(f"[{key}]" for key in claim.evidence_ids)
        return f"- {label}{plain(claim.text)} {refs}"

    lines.extend(bullet("", c) for c in result.requirements)
    if not result.requirements:
        lines.append("未提取到明确要求。")
    lines += ["", "## 核查发现", ""]
    lines.extend(bullet(f"【{CATEGORIES[c.category]}】", c) for c in result.findings)
    lines += ["", "## 需要补充或确认", ""]
    lines.extend(f"- {plain(s)}" for s in result.missing_materials or ["未发现需补充项。"])
    lines += ["", "## 证据索引", ""]
    scope = {f.file_id: f.scope for f in state.available_files}
    for ev in state.evidence:
        if ev.evidence_id in cited:
            lines.append(
                f"- [{ev.evidence_id}] {scope[ev.file_id]}/{plain(ev.file_name)} · {ev.source_location}"
            )
    return "\n".join(lines) + "\n"


class RunStore:
    def __init__(
        self,
        root: Path,
        state: AgentState,
        model: str,
        secret: str = "",
        redact: Callable[[str], str] | None = None,
    ):
        if not re.fullmatch(r"[a-f0-9]{32}", state.task_id):
            raise ValueError("非法任务编号")
        root.mkdir(parents=True, exist_ok=True)
        if is_link(root):
            raise ValueError("日志根目录不得为链接")
        self.path = root / state.task_id
        self.path.mkdir()
        self.model = model
        self._secret = secret
        self._redact = redact

    def clean(self, text: str) -> str:
        if self._redact:
            text = self._redact(text)
        if self._secret:
            text = text.replace(self._secret, "[REDACTED]")
        text = re.sub(r"(?i)\bBearer\s+[\w.~+/=-]+|\bsk-[A-Za-z0-9_-]{10,}", "[REDACTED]", text)
        return re.sub(r"(?is)<(?:think|analysis)>.*?(?:</(?:think|analysis)>|\Z)", "", text)

    def safe_json(self, payload: dict, indent=None) -> str:
        # 在 JSON 转义前处理原始字符串，嵌套参数也须脱敏。
        def sanitize(value):
            if isinstance(value, str):
                return self.clean(value)
            if isinstance(value, dict):
                return {self.clean(k): sanitize(v) for k, v in value.items()}
            if isinstance(value, list):
                return [sanitize(v) for v in value]
            return value

        return json.dumps(sanitize(payload), ensure_ascii=False, indent=indent)

    def event(self, state: AgentState, event: str, started: float, **fields) -> None:
        row = {
            "task_id": state.task_id,
            "step": state.current_step,
            "timestamp": datetime.now(UTC).isoformat(),
            "model": self.model,
            "prompt_version": VERSION,
            "event": event,
            "tool_call_id": None,
            "tool_name": None,
            "tool_arguments": None,
            "tool_result": None,
            "execution_time": round(perf_counter() - started, 6),
            "token_usage": None,
            "status": state.task_status.value,
            "error": None,
            **fields,
        }
        with (self.path / "trace.jsonl").open("a", encoding="utf-8") as f:
            f.write(self.safe_json(row) + "\n")

    def save(self, state: AgentState) -> None:
        tmp = self.path / "state.tmp"
        tmp.write_text(self.safe_json(state.model_dump(mode="json"), 2), encoding="utf-8")
        tmp.replace(self.path / "state.json")
        if state.final_result:
            (self.path / "report.md").write_text(
                self.clean(report(state, self.model)), encoding="utf-8"
            )


def read_trace(root: Path, task_id: str) -> list[dict]:
    if not re.fullmatch(r"[a-f0-9]{32}", task_id):
        raise ValueError("请输入完整的任务编号")
    path = root / task_id / "trace.jsonl"
    if any(is_link(p) for p in (root, path.parent, path)):
        raise ValueError("不读取链接")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
