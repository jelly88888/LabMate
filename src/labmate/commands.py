"""V0.2 子命令。没有明确选定接收方和发送范围时，只进行离线操作。"""

import argparse
from pathlib import Path

from .config import Settings
from .course import resolve
from .journal import restore
from .knowledge import Library
from .models import Status
from .providers.multimodal import MultiProvider
from .session import Session

COMMANDS = {"run", "resume", "index", "materials", "eval"}
GOAL = "核对本次实验材料，按教师要求形成带证据的报告草稿。"


def parser():
    p = argparse.ArgumentParser(description="LabMate V0.2 · 课程索引、实验草稿和断点恢复")
    p.add_argument("command", choices=sorted(COMMANDS))
    p.add_argument("--course")
    p.add_argument("--job")
    p.add_argument("--request")
    p.add_argument("--run-id")
    p.add_argument("--answer", help="仅对本次任务有效的实际补充说明")
    p.add_argument("--step", action="store_true")
    p.add_argument("--demo", action="store_true")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--online", action="store_true")
    group.add_argument("--offline", action="store_true")
    p.add_argument("--vision", action="store_true")
    p.add_argument("--embeddings", action="store_true")
    p.add_argument("--json-actions", action="store_true")
    p.add_argument("--max-steps", type=int)
    return p


def line(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def execute(argv):
    if argv[0] not in COMMANDS:
        if len(argv) < 2:
            raise ValueError("请提供课程和实验编号，例如 dsp 01")
        argv = ["run", "--course", argv[0], "--job", argv[1], *argv[2:]]
    args = parser().parse_args(argv)
    root = Path.cwd()
    if args.command == "eval":
        if args.online:
            raise ValueError("批量评测仅支持离线")
        from .benchmark import benchmark

        return benchmark(root)
    settings = Settings.load()
    if args.max_steps is not None:
        settings = Settings.model_validate({**settings.model_dump(), "max_steps": args.max_steps})
    old = None
    if args.command == "resume":
        old = restore(root, args.run_id or "")
        if args.course or args.job or args.request or args.demo:
            raise ValueError("恢复任务不能切换课程、实验或目标")
        if old.status == Status.COMPLETED:
            raise ValueError("该任务已完成，请为新核查创建独立任务")
        course, job = resolve("", old.course_id, old.experiment_id)
        request = old.user_request
        demo = old.demo
    else:
        if args.answer or args.run_id:
            raise ValueError("补充答复和任务编号仅用于 resume")
        request = args.request or GOAL
        course, job = resolve(request, args.course, args.job, args.command != "index")
        demo = True if args.demo else None
    lib = Library(root, course, job, demo, secret=settings.api_key.get_secret_value())
    print(
        "模拟教学材料" if lib.demo else "本地课程材料",
        course.name,
        "实验",
        job or "课程级",
        "新增或更新",
        lib.changed,
        "缓存命中",
        lib.cache_hits,
    )
    if args.command in {"index", "materials"}:
        for doc in lib.listing():
            print(
                doc["document_id"], doc["parse_status"], doc["file_path"], doc["chunks"], "个片段"
            )
        print("本地 SQLite 索引，关键词检索 BM25。")
        return 0
    if (args.vision or args.embeddings or args.json_actions) and not args.online:
        raise ValueError("视觉服务、向量 API 和 JSON 兼容协议需指定 --online")
    provider = None
    if args.online:
        print("接收地址", settings.endpoint(), "模型", settings.model)
        if args.vision and not settings.vision_model:
            raise ValueError("请配置 LABMATE_VISION_MODEL")
        if args.vision:
            print("允许按调用发送图像和关键帧，视觉模型", settings.vision_model)
        if args.embeddings:
            print(
                "向量模型",
                settings.embedding_model or "未配置，仅使用 BM25",
                "配置后可能发送全部候选文本片段。",
            )
        print("可能发送本次请求、历史答复、课程规则及下列文件名和内容。")
        for doc in lib.docs.values():
            print(doc.file_path)
        if line("同意本次发送及可能费用请输入 SEND > ") != "SEND":
            print("已取消发送。")
            return 2
        provider = MultiProvider(settings, confirmed=True, json_actions=args.json_actions)
    rt = Session(
        root,
        lib,
        request,
        settings=settings,
        previous=old,
        answer=args.answer,
        provider=provider,
        vision=args.vision,
        embeddings=bool(args.embeddings and settings.embedding_model),
    )
    s = rt.state
    print("任务编号", s.task_id)
    print("输出目录", rt.store.path)
    while s.status == Status.RUNNING:
        if args.step and line("回车执行一轮，输入 q 保存暂停 > ").lower() == "q":
            return 2
        start = len(s.tool_history)
        rt.step()
        for rec in s.tool_history[start:]:
            print(
                s.current_step, rec.tool_call_id, rec.name, rt.store.clean(rec.result.error or "ok")
            )
    print(
        s.status.value,
        "完成",
        len(s.completed_requirements),
        "/",
        len(s.task_requirements),
        "冲突",
        len(s.conflicts),
        "检索",
        s.retrieval_mode,
    )
    if s.pending_question:
        print(rt.store.clean(s.pending_question))
        print(f"补充后运行 uv run --frozen labmate resume --run-id {s.task_id}")
    if s.status in {Status.FAILED, Status.LIMIT}:
        print(rt.store.clean(s.errors[-1]))
        return 1
    return 0
