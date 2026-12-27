"""冻结评测输入，比较受约束的原始底座、LoRA 和合成错误后的恢复。"""

import argparse
import json
import os
import subprocess
from functools import partial
from pathlib import Path
from uuid import uuid4

from .data import dump, sha
from .grounded import request
from .student import DEV, REGRESSION, play

EXTRA = (
    "ds-15-resume",
    "dsp-14-two_part",
    "mcu-15-static",
    "ds-14-history",
    "dsp-15-foreign",
    "mcu-14-conflict",
    "ds-14-injection",
    "dsp-15-exercise",
    "mcu-14-record",
    "ds-15-conflict",
    "dsp-14-complete",
    "mcu-15-two_part",
)


def evaluate(run, groups, aliases=False):
    python = Path(".labmate/sft-env") / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    out = Path(".labmate/closed") / uuid4().hex
    print(out, flush=True)
    cmd = [str(python), "-m", "posttrain.branch"]
    from posttrain.cold import MODEL, REV

    if run:
        stats = json.loads((run / "metrics.json").read_text("utf8"))
        style = stats.get("style", "raw")
        aliases = stats.get("aliases", False)
        cmd += ["--run", str(run)]
    else:
        stats = {"adapter": None}
        style = "receipt"
        cmd += ["--base"]
        if aliases:
            cmd.append("--aliases")
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf8",
        env={**os.environ, "PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1"},
    ) as proc:
        log = []

        def predict(batch):
            proc.stdin.write(dump(batch) + "\n")
            proc.stdin.flush()
            reply = proc.stdout.readline()
            if not reply:
                raise RuntimeError("模型进程中止")
            result = json.loads(reply)
            for x, y in zip(batch, result, strict=True):
                if y not in x["options"]:
                    raise ValueError("超出可见动作空间")
                log.append(dict(prompt=sha(x), candidates=len(x["options"]), choice=sha(y)))
            return result

        for group in groups:
            cases = {"extra": EXTRA, "regression": REGRESSION}.get(group, DEV)
            summary = []
            log.clear()
            for start in range(0, len(cases), 6):
                summary += play(
                    predict,
                    out / group / str(start),
                    MODEL,
                    REV,
                    inputs=partial(request, style=style),
                    cases=cases[start : start + 6],
                    faults=group == "faults",
                    regression=group == "regression",
                )
            result = dict(
                style=style,
                aliases=aliases,
                group=group,
                adapter=stats["adapter"],
                passed=sum(x["passed"] for x in summary),
                cases=summary,
                decisions=len(log),
                min_options=min(t["candidates"] for t in log),
            )
            (out / group / "report.json").write_text(dump(result), "utf8")
            (out / group / "decisions.json").write_text(dump(log), "utf8")
            print(group, result["passed"], len(summary), len(log), flush=True)
        proc.stdin.close()
        if proc.wait(timeout=60):
            raise ValueError("模型异常退出")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--base", action="store_true")
    g.add_argument("--run", type=Path)
    p.add_argument(
        "--aliases", action="store_true", help="对底座使用文档别名；适配器自动读取训练设置"
    )
    p.add_argument(
        "--groups",
        nargs="+",
        choices=["original", "faults", "extra", "regression"],
        default=["original"],
    )
    a = p.parse_args()
    evaluate(a.run, a.groups, a.aliases)
