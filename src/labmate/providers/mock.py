"""离线协议替身。可脚本化故障，也能处理仓库内的有限教学格式。

不访问磁盘、不调用工具实现、不读取标准答案。仅由已返回的 tool 消息生成下轮请求。
这里的模板识别规则不参与在线决策。
"""

import json
import re
from collections.abc import Iterable

from ..models import Reply, ToolCall
from . import ProviderError


class MockProvider:
    model = "mock-demo-v1"

    def __init__(self, script: Iterable[Reply | Exception] | None = None):
        self.script = iter(script) if script is not None else None
        self.serial = 0

    def _call(self, name: str, **kwargs) -> ToolCall:
        self.serial += 1
        return ToolCall(
            id=f"demo_{self.serial}", name=name, arguments=json.dumps(kwargs, ensure_ascii=False)
        )

    def respond(self, messages: list[dict], tools: list[dict]) -> Reply:
        if self.script is not None:
            item = next(self.script, None)
            if item is None:
                raise ProviderError("mock_script_exhausted")
            if isinstance(item, Exception):
                raise item
            return item
        files = None
        data = {}
        parts = {}
        spacing = None
        for message in messages:
            if message["role"] != "tool":
                continue
            data = json.loads(message["content"]).get("data") or {}
            if "files" in data:
                files = data["files"]
            if "spacing_hz" in data:
                spacing = data
            for part in data.get("evidence", []):
                parts.setdefault(part["file_name"], part)
        if files is None:
            return Reply(calls=[self._call("list_files")])
        task_files = [f for f in files if f["scope"] == "task"]
        readers = {"text": "read_text", "code": "read_source_code", "document": "read_document"}
        if not parts and task_files and messages[-1]["role"] == "tool" and "files" in data:
            return Reply(
                calls=[
                    self._call(readers[f["kind"]], file_id=f["file_id"]) for f in task_files[:16]
                ]
            )
        if not parts:
            return Reply(
                calls=[
                    self._call(
                        "ask_user",
                        question="请在作业目录提供可读取的教师要求、代码或结果后重启任务。",
                    )
                ]
            )

        result = _demo(parts, spacing, "任务类型为 inventory" in messages[0]["content"])
        if "fft_points" in result:
            return Reply(calls=[self._call("calculate_fft_spacing", **result)])
        return Reply(calls=[self._call("submit_review", **result)])


def _number(text: str, pattern: str) -> int | None:
    match = re.search(pattern, text)
    return int(match[1]) if match else None


def _demo(parts: dict, spacing: dict | None, inventory: bool) -> dict:
    """仅支持示例的字段约定。每个结论必须引用本次工具返回的证据。"""
    teacher = "教师要求.md"

    def content(name):
        return parts.get(name, {}).get("content", "")

    def ids(*names):
        return [parts[n]["evidence_id"] for n in names if n in parts]

    req = content(teacher).strip()
    instructions = " ".join(s.strip() for s in req.splitlines() if s and not s.startswith("#"))
    report = {
        "requirements": [{"text": (instructions or req)[:1500], "evidence_ids": ids(teacher)}]
        if req
        else [],
        "findings": [],
        "missing_materials": [],
        "verdict": "consistent",
    }

    def add(category, text, *names):
        report["findings"].append({"category": category, "text": text, "evidence_ids": ids(*names)})

    def missing(what):
        report["verdict"] = "insufficient"
        report["missing_materials"].append(what)

    if not req:
        missing("请提供可识别的教师要求.md。")
        add(
            "unconfirmed", "已取得材料，缺少可识别的教师要求，无法判定是否符合。", next(iter(parts))
        )
        return report
    pairs = {
        "信号处理": ("spectrum.m", "结果.txt"),
        "LED": ("led.c", "现象.txt"),
        "DFS": ("dfs.py", "输出.txt"),
    }
    scene = next((k for k in pairs if k in req), None)
    if scene is None:
        missing("请人工核对，离线示例不支持该任务格式。")
        add("unconfirmed", "已读取要求，离线模板不能进行此类核查。", teacher)
        return report
    source, record = pairs[scene]
    code, output = content(source), content(record)
    if not code:
        missing(f"请补充可读的源代码 {source}。")
    if not output:
        missing(
            "请补充开发板实测现象、照片或视频记录。"
            if scene == "LED"
            else f"请补充运行记录 {record}。"
        )
    if inventory or not code:
        add("inference", f"当前模板识别到 {len(parts)} 份非空材料。", *parts)
        return report
    if scene == "信号处理":
        fs = _number(code, r"Fs\s*=\s*(\d+)\s*;")
        length = _number(code, r"N\s*=\s*(\d+)\s*;")
        shown = _number(code, r"x\(1:(\d+)\)")
        n = length if re.search(r"fft\(x\)", code) else _number(code, r"fft\(x,\s*(\d+)\)")
        if not all((fs, shown, n)):
            missing("请确认采样率、显示点数和实际 FFT 点数。")
            add("unconfirmed", "无法从模板代码确定 FFT 参数。", source)
            return report
        if not spacing:
            return {"sample_rate_hz": fs, "fft_points": n}
        add("expected", f"时域仅显示前 {shown} 点，FFT 使用 {n} 点。", source)
        add("theory", f"相邻频点间隔 Δf = {fs}/{n} = {spacing['spacing_hz']:.8f} Hz。", source)
        required = (
            _number(req, r"采样率\s*=\s*(\d+)"),
            _number(req, r"信号长度\s*=\s*(\d+)"),
            _number(req, r"时域显示点数\s*=\s*(\d+)"),
        )
        observed = (
            _number(output, r"FFT 点数\s*=\s*(\d+)"),
            _number(output, r"时域显示点数\s*=\s*(\d+)"),
        )
        if required != (fs, n, shown) or n != length or (output and observed != (n, shown)):
            report["verdict"] = "conflict"
            report["missing_materials"].append("请确认教师要求、实际采样率、FFT 点数及显示设置。")
            add("inference", "教师要求、程序或记录中的参数存在冲突。", teacher, source, record)
        elif output:
            add("inference", "要求、代码和记录中的点数一致。", teacher, source, record)
    elif scene == "LED":
        delay = _number(code, r"delay_ms\((\d+)\)")
        if "LED_Toggle();" in code and delay:
            add("expected", f"代码预期每隔约 {delay} ms 翻转一次 LED 电平。", source)
            if delay != _number(req, r"每隔\s*(\d+)"):
                report["verdict"] = "inconsistent"
                add("inference", "程序延时与要求不一致。", teacher, source)
        else:
            missing("请确认电平翻转和延时函数。")
            add("unconfirmed", "未识别到示例中的 LED 控制语句。", source)
        if not output:
            add("unconfirmed", "未提供实测记录，无法确认板上 LED 是否按预期闪烁。", teacher, source)
        else:
            add("observation", "所给记录写明：" + output[:500], record)
            missing("离线模板不能核实开发板现象，请人工比对。")
    elif scene == "DFS":
        try:
            expected = _dfs(req, code)
        except (ValueError, KeyError, TypeError, RecursionError):
            missing("请确认邻接表、起点和 DFS 访问规则。")
            add("unconfirmed", "图或程序与支持的 DFS 模板不符。", teacher, source)
            return report
        add("expected", f"按题设邻接顺序递归，预期 DFS 为 {expected}。", teacher, source)
        if output:
            actual = " ".join(output.split("DFS =")[-1].split())
            add("observation", f"提供的输出为 {actual[:500]}。", record)
            same = actual == expected
            report["verdict"] = "consistent" if same else "inconsistent"
            add(
                "inference",
                "输出序列与题设" + ("一致。" if same else "不一致。"),
                teacher,
                source,
                record,
            )
    return report


def _dfs(req: str, code: str) -> str:
    # 解析受限的 JSON 邻接表，使用本项目的遍历函数，不运行材料中的 Python。
    graph = json.loads(req.partition("邻接表 = ")[2].split("\n")[0])
    source_graph = json.loads(code.partition("graph = ")[2].split("\n")[0])
    if (
        not isinstance(graph, dict)
        or source_graph != graph
        or len(graph) > 80
        or 'dfs("A")' not in code
        or "for neighbor in graph[v]:" not in code
    ):
        raise ValueError
    visited = []

    def visit(vertex):
        if vertex not in visited:
            visited.append(vertex)
            for neighbor in graph[vertex]:
                visit(neighbor)

    visit("A")
    return " ".join(visited)
