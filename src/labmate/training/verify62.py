"""逐轮核查原始回放、输入摘要、候选范围和被执行的原生调用；不会再次推理。"""

import argparse
import json
from collections import Counter
from pathlib import Path

from .closed import EXTRA
from .data import dump, sha
from .distill import read
from .grounded import request
from .runner import replay, summary
from .student import DEV, REGRESSION


def verify_group(folder, adapter):
    group = folder.name
    if group not in ("original", "extra", "faults", "regression"):
        raise ValueError("未知分组")
    expected = {"extra": EXTRA, "regression": REGRESSION}.get(group, DEV)
    report = json.loads((folder / "report.json").read_text("utf8"))
    if report["group"] != group or report["adapter"] != adapter:
        raise ValueError("模型或分组不一致")
    records = list(read([folder]))
    if [r["task_id"] for r in records] != ["lab61-" + uid for uid in expected]:
        raise ValueError("封存任务不匹配")
    choices = []
    failures = Counter()
    cases = []
    for i, r in enumerate(records):
        replay(r)
        if r["provider"] != "student" or r["split"] != ("test" if group == "regression" else "dev"):
            raise ValueError("学生回放的划分错误")
        by_model = 0
        for j, s in enumerate(r["steps"]):
            if group == "faults" and j == 1 + i % 3:
                if json.loads(s["messages"][1]["content"])["ok"]:
                    raise ValueError("未发生预设错误")
                continue
            inputs = request(
                dict(input=r["input"], steps=r["steps"][:j]), report.get("style", "raw")
            )
            choice = [
                dict(name=x["name"], arguments=json.loads(x["arguments"])) for x in s["action"]
            ]
            if choice not in inputs["options"]:
                raise ValueError("未执行候选动作")
            for msg in s["messages"][1:]:
                result = json.loads(msg["content"])
                if not result["ok"]:
                    failures[result["error"]] += 1
            by_model += 1
            choices.append(
                (
                    i // 6,
                    by_model,
                    i,
                    dict(prompt=sha(inputs), choice=sha(choice), candidates=len(inputs["options"])),
                )
            )
        cases.append(
            dict(
                task=r["task_id"],
                passed=r["score"]["passed"],
                reason=r["reason"],
                reward=r["score"]["reward"],
                steps=r["step_count"],
                errors=len(r["errors"]),
            )
        )
    log = json.loads((folder / "decisions.json").read_text("utf8"))
    metrics = summary(records)
    if log != [x[-1] for x in sorted(choices)] or len(log) != report["decisions"]:
        raise ValueError("模型输入或选择日志不一致")
    if (
        report["cases"] != cases
        or report["passed"] != metrics["passed"]
        or min(x["candidates"] for x in log) != report["min_options"]
    ):
        raise ValueError("统计不符")
    # 并行批次的快照耗时包括等待其他样本和进程加载，不能当作独立推理时延。
    metrics["batch_wall_seconds_mean"] = metrics.pop("latency")
    return dict(**report, metrics=metrics, model_tool_errors=dict(failures), log_digest=sha(log))


def verify_run(folder, run=None):
    training = None
    adapter = None
    if run:
        import hashlib

        training = json.loads((run / "metrics.json").read_text("utf8"))
        adapter = hashlib.sha256(
            (run / "adapter/adapter_model.safetensors").read_bytes()
        ).hexdigest()
        if adapter != training["adapter"]:
            raise ValueError("适配器校验失败")
        training["loss_start"] = training["history"][0]
        training["loss_end"] = training.pop("history")[-1]
    groups = {f.name: verify_group(f, adapter) for f in sorted(folder.iterdir()) if f.is_dir()}
    if training and any(
        g.get("style", "raw") != training.get("style", "raw")
        or g.get("aliases", False) != training.get("aliases", False)
        for g in groups.values()
    ):
        raise ValueError("观察或文档编号设置不匹配")
    if "original" not in groups and set(groups) != {"regression"}:
        raise ValueError("缺少原有六题")
    return {"training": training, "groups": groups}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("--run", type=Path)
    args = p.parse_args()
    print(dump(verify_run(args.folder, args.run)))
