"""用实际失败回执向百炼教师请求一次修正，只监督经再执行核验的教师调用。"""

import argparse
import getpass
import json
import os
from contextlib import contextmanager
from pathlib import Path

from ..config import Settings
from ..providers import ProviderError
from .bailian import MODELS, URL, Quota, Teacher
from .collect import is_link
from .curriculum import check_bank, item
from .data import dump, sha
from .distill import BLOCK
from .env import PROFILE, Environment
from .runner import write

KINDS = ("wrong_type", "unknown_id", "unknown_tool", "bad_query")
NOTE = "\n前面的尝试由测试程序给出。观察最近一次失败回执，仅通过一次原生调用纠正失败动作，保留原来的目的。不要解释或重复已成功的动作。"


def schedule(role):
    i = list(MODELS).index(role)
    return [
        (
            f"lab61-{('ds', 'dsp', 'mcu')[(k + i) % 3]}-{(k + 2 * i) % 14:02}-{('complete', 'static', 'prediction')[k // 4 % 3]}",
            KINDS[(k + i) % 4],
        )
        for k in range(16)
    ]


@contextmanager
def challenge(uid, kind):
    check_bank()
    if item("oracle", uid)["split"] != "train" or kind not in KINDS:
        raise ValueError("只允许已核对的训练题")
    with Environment(profile=PROFILE) as env:
        env.reset(uid, 621)
        env.step({"name": "list_materials"})
        docs = json.loads(env.record["steps"][0]["messages"][1]["content"])["data"]["documents"]
        source = next(d["document_id"] for d in docs if d["file_name"].startswith("main."))
        guide = next(d["document_id"] for d in docs if d["file_name"] == "guide.txt")
        args = {
            "wrong_type": ("inspect_code", dict(document_id=guide)),
            "unknown_id": ("inspect_code", dict(document_id="Dunknown")),
            "unknown_tool": ("search_knowledge_base", dict(query=env.row["task"])),
            "bad_query": ("search_knowledge", dict(query="", top_k=-1)),
        }
        name, params = args[kind]
        if name == "inspect_code":
            env.step(dict(name="search_knowledge", arguments={"query": env.row["task"]}))
        env.step(dict(name=name, arguments=params))
        if json.loads(env.record["steps"][-1]["messages"][1]["content"])["ok"]:
            raise ValueError("预设错误没有真实发生")
        messages = env.observation["messages"]
        messages[0]["content"] += NOTE
        yield env, messages, source


def validate(env, action, source, kind):
    env.step(action)
    step = env.record["steps"][-1]
    if len(step["action"]) != 1 or not json.loads(step["messages"][1]["content"])["ok"]:
        return False
    c = step["action"][0]
    args = json.loads(c["arguments"])
    if kind in {"wrong_type", "unknown_id"}:
        return c["name"] == "inspect_code" and args.get("document_id") == source
    return (
        c["name"] == "search_knowledge"
        and bool(args.get("query", "").strip())
        and any(
            env.row["task"][i : i + 2] in args["query"] for i in range(2, len(env.row["task"]) - 1)
        )
    )


def verify(row):
    if (
        sha({k: v for k, v in row.items() if k != "hash"}) != row["hash"]
        or row["dataset"] != check_bank()["checksum"]
    ):
        raise ValueError("纠错数据被修改")
    if (
        row["model"] not in MODELS.values()
        or row["profile"] != PROFILE
        or row["source"] != "teacher_repair"
        or row["schema"] != "labmate.repair.v1"
    ):
        raise ValueError("纠错数据来源不符")
    with challenge(row["task"], row["kind"]) as (env, messages, source):
        accepted = validate(env, row["action"], source, row["kind"])
        if (
            messages + env.record["steps"][-1]["messages"] != row["messages"]
            or row["tools"] != env.observation["tools"]
            or row["loss_mask"] != [0] * len(messages) + [1] + [0] * len(row["action"])
            or accepted != row["verified"]
        ):
            raise ValueError("纠错重放不一致")
    total = row["usage"].get("total_tokens")
    return bool(accepted and type(total) is int and total > 0 and not BLOCK.search(dump(row)))


def collect(role, key, cap=100000, root=Path(".labmate")):
    if not key:
        raise ValueError("缺少授权")
    model = MODELS[role]
    folder = root / "teachers62" / ("repair-" + role)
    if any(is_link(p) for p in (root, folder.parent, folder)):
        raise ValueError("拒绝链接")
    folder.mkdir(parents=True, exist_ok=True)
    quota = Quota(root, cap)
    config = Settings(api_key=key, base_url=URL, model=model, max_output=768, max_retries=0)
    lock = folder / "active.lock"
    lock.touch(exist_ok=False)
    try:
        for uid, kind in schedule(role):
            dest = folder / f"{uid}-{kind}.json"
            if is_link(dest):
                raise ValueError("拒绝链接")
            if dest.exists():
                verify(json.loads(dest.read_text("utf8")))
                continue
            if (folder / "pause").exists() or quota.remaining(model) < 18000:
                break
            with challenge(uid, kind) as (env, messages, source):
                provider = Teacher(config, quota)
                tools = env.observation["tools"]
                try:
                    reply = provider.respond(messages, tools)
                except ProviderError:
                    print(role, quota.error or "请求失败，停止", flush=True)
                    break
                if not reply.calls or quota.error or not provider.requests[-1]["usage"]:
                    print(role, "未提供完整调用或用量，停止", flush=True)
                    break
                action = [c.model_dump() for c in reply.calls]
                if key in dump(action) or BLOCK.search(dump(action)):
                    raise ValueError("输出拒收")
                passed = validate(env, action, source, kind)
                step = env.record["steps"][-1]
                row = dict(
                    schema="labmate.repair.v1",
                    source="teacher_repair",
                    profile=PROFILE,
                    task=uid,
                    kind=kind,
                    dataset=check_bank()["checksum"],
                    model=model,
                    verified=passed,
                    tools=tools,
                    messages=messages + step["messages"],
                    action=step["action"],
                    loss_mask=[0] * len(messages) + [1] + [0] * len(step["action"]),
                    usage=provider.requests[-1]["usage"],
                )
                row["hash"] = sha(row)
                ok = verify(row)
                write(dest, [row])
                print(role, uid, kind, ok, quota.reserved, flush=True)
    finally:
        lock.unlink()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--role", choices=MODELS, required=True)
    p.add_argument("--confirm-free-only", action="store_true")
    args = p.parse_args()
    if args.confirm_free_only:
        collect(args.role, os.getenv("DASHSCOPE_API_KEY") or getpass.getpass("仅本进程输入密钥："))
    else:
        print(schedule(args.role))
