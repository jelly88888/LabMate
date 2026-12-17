"""交互式入口。在线发送在构造 Provider 前单独确认，默认一律离线。"""

import argparse
import json
import sys
from pathlib import Path

from .config import Settings
from .materials import Catalog
from .models import Status
from .providers.mock import MockProvider
from .providers.openai import OpenAIProvider
from .runtime import Runtime
from .storage import read_trace

RUNS = Path("runs")
DEFAULT_GOAL = "请检查实验材料是否完整，提取教师要求，对比代码和结果，指出缺失项并生成核查报告。"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LabMate 实验材料核查")
    parser.add_argument("--course", help="课程编号")
    parser.add_argument("--task-dir", type=Path, help="当前作业材料目录")
    parser.add_argument(
        "--courses-root", type=Path, help="可选课程库，只授权其下与课程编号同名的子目录"
    )
    parser.add_argument("--goal", help="自然语言任务")
    parser.add_argument("--mode", choices=["mock", "online"], default="mock")
    parser.add_argument("--task-type", choices=["review", "inventory"], default="review")
    parser.add_argument("--max-steps", type=int, help="模型轮数上限")
    parser.add_argument("--step", action="store_true", help="每轮前按回车，输入 q 停止")
    parser.add_argument("--trace", metavar="TASK_ID", help="打印已保存的 JSONL 轨迹")
    return parser


def _input(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def _run(args) -> int:
    if args.trace:
        for row in read_trace(RUNS, args.trace):
            print(json.dumps(row, ensure_ascii=False))
        return 0
    settings = Settings.load()
    course = args.course or _input("课程编号 > ")
    folder = str(args.task_dir) if args.task_dir else _input("作业目录 > ")
    if not folder:
        raise ValueError("需要明确指定作业目录")
    goal = args.goal or _input(f"任务目标（回车采用“{DEFAULT_GOAL}”）> ") or DEFAULT_GOAL
    catalog = Catalog(Path(folder), course, args.courses_root)
    if args.mode == "online":
        endpoint = settings.endpoint()
        print(f"在线目标 {endpoint}　模型 {settings.model}")
        print("将发送用户目标、课程编号、工具结果、后续答复及可能读取的以下材料。")
        for scope, root in catalog.roots.items():
            print(scope, root)
        for item in catalog.files.values():
            print(item.scope, item.file_name, item.size, "bytes")
        if _input("仅同意本次任务发送上述内容时输入 SEND > ") != "SEND":
            print("已取消，未调用在线模型。")
            return 2
        provider = OpenAIProvider(settings, confirmed=True)
    else:
        print("Mock 离线教学模式，仅验证程序行为。")
        provider = MockProvider()
    runtime = Runtime(
        catalog,
        goal,
        provider,
        runs=RUNS,
        task_type=args.task_type,
        secret=settings.api_key.get_secret_value(),
        max_steps=settings.max_steps if args.max_steps is None else args.max_steps,
    )
    state = runtime.state
    print("任务编号", state.task_id)
    print("保存目录", runtime.store.path.resolve())
    while state.task_status in {Status.PENDING, Status.RUNNING, Status.WAITING}:
        if state.task_status == Status.WAITING:
            answer = _input(f"{runtime.store.clean(state.pending_question or '')}（回车暂停）> ")
            if not answer:
                break
            runtime.answer(answer)
        if args.step and _input("回车执行下一轮，q 停止 > ").lower() == "q":
            break
        start = len(state.tool_history)
        runtime.step()
        for record in state.tool_history[start:]:
            outcome = "ok" if record.result.ok else record.result.error
            print(
                runtime.store.clean(
                    f"轮次 {record.step}　{record.tool_call_id}　{record.name}　{outcome}"
                )
            )
    print("任务状态", state.task_status.value)
    if state.final_result:
        print((runtime.store.path / "report.md").read_text(encoding="utf-8"))
        return 0
    if state.errors:
        print("最近错误", runtime.store.clean(state.errors[-1]), file=sys.stderr)
    return 1 if state.task_status in {Status.LIMIT, Status.FAILED} else 2


def main() -> int:
    try:
        if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
            from .commands import execute

            return execute(sys.argv[1:])
        return _run(_parser().parse_args())
    except (OSError, ValueError) as exc:
        # 配置解析异常可能带输入值，避免回显敏感环境变量。
        message = str(exc) if type(exc) is ValueError else type(exc).__name__
        print("启动或保存失败", message, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("用户已中止。", file=sys.stderr)
        return 130
