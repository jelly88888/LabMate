"""通过本地 stdio 暴露单次授权的一个实验，每个服务进程持有独立证据集合。"""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from .actions import Workspace, registry
from .config import Settings
from .course import courses, safe_dir
from .domain import SessionState
from .knowledge import Library
from .models import ToolCall, ToolResult

TOOLS = {
    "list_materials": "list_materials",
    "search_knowledge": "search_knowledge",
    "read_evidence": "read_evidence",
    "inspect_source_code": "inspect_code",
    "calculate_fft_spacing": "calculate_fft_spacing",
    "check_requirements": "check_requirements",
    "check_conflicts": "check_conflicts",
    "generate_report": "generate_draft",
    "validate_citations": "validate_citations",
}


def build_server(root: Path, course_id: str, job: str, *, demo=True, goal="核查实验材料"):
    cfg = Settings.load(root / ".env")
    course = courses(root)[course_id]
    lib = Library(root, course, job, demo=demo, secret=cfg.api_key.get_secret_value())
    state = SessionState(
        task_id=uuid4().hex, course_id=course_id, experiment_id=job, demo=demo, user_request=goal
    )
    ctx = Workspace(state, lib)
    tools = registry()
    server = Server("labmate")
    audit = safe_dir(root, "runs", "mcp")
    audit.mkdir(parents=True, exist_ok=True)
    log = audit / (state.task_id + ".jsonl")
    with log.open("x", encoding="utf8"):
        pass
    lock = asyncio.Lock()

    @server.list_tools()
    async def discover():
        result = [
            types.Tool(
                name="list_courses",
                description="列出本次授权的课程",
                inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
            )
        ]
        for name, internal in TOOLS.items():
            tool = tools.tools[internal]
            result.append(
                types.Tool(
                    name=name,
                    description=tool.description,
                    inputSchema=tool.parameters.model_json_schema(),
                )
            )
        return result

    # 统一使用 Registry 的严格参数模型，避免 SDK 报错把原始参数写入日志。
    @server.call_tool(validate_input=False)
    async def invoke(name: str, arguments: dict):
        async with lock:
            start = perf_counter()
            uid = uuid4().hex
            if name == "list_courses":
                if arguments:
                    result = ToolResult(ok=False, error="invalid_parameters")
                else:
                    result = ToolResult(
                        ok=True,
                        data={"courses": [{"id": course_id, "name": course.name, "job": job}]},
                    )
            elif name not in TOOLS:
                result = ToolResult(ok=False, error="unknown_tool")
            else:
                try:
                    call = ToolCall(
                        id=uid,
                        name=TOOLS[name],
                        arguments=json.dumps(arguments, ensure_ascii=False, allow_nan=False),
                    )
                    result = tools.invoke(ctx, call)
                except (ValueError, RecursionError, TypeError):
                    result = ToolResult(ok=False, error="invalid_parameters")
            row = {
                "timestamp": datetime.now(UTC).isoformat(),
                "task_id": state.task_id,
                "tool_call_id": uid,
                "tool": name if name in TOOLS or name == "list_courses" else "unknown",
                "ok": result.ok,
                "error": (result.error or "").partition(":")[0],
                "seconds": perf_counter() - start,
            }
            if log.is_symlink() or log.stat().st_nlink != 1:
                raise ValueError("日志路径异常")
            with log.open("a", encoding="utf8") as f:
                f.write(json.dumps(row) + "\n")
            wire = json.dumps(
                {"call_id": uid, **result.model_dump(mode="json")}, ensure_ascii=False
            )
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=wire)], isError=not result.ok
            )

    return server


async def serve():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--course", required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument("--goal", default="核查实验材料")
    parser.add_argument(
        "--allow-local-materials",
        action="store_true",
        help="明确允许本地客户端访问指定真实实验和课程资料",
    )
    args = parser.parse_args()
    server = build_server(
        Path.cwd(), args.course, args.job, demo=not args.allow_local_materials, goal=args.goal
    )
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve())
