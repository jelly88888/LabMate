"""默认只读教学集，只有显式 --output 才保存结果。"""

import argparse
import json
from pathlib import Path

from labmate.bench import AXES, RunConfig
from labmate.benchmark import benchmark_v3
from labmate.config import Settings

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", default="offline")
    parser.add_argument("--split", default="dev")
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument("--case-id", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--budget", type=float, default=0)
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--confirm-synthetic-live", action="store_true")
    parser.add_argument("--axis", choices=[*AXES, "all"], default=None)
    parser.add_argument("--output", type=Path)
    for key, values in AXES.items():
        default = RunConfig.model_fields[key].default
        parser.add_argument(
            "--" + key.replace("_", "-"),
            default=default,
            **(
                {"action": argparse.BooleanOptionalAction}
                if type(default) is bool
                else {"choices": values}
            ),
        )
    opts = vars(parser.parse_args())
    output = opts.pop("output")
    axis = opts.pop("axis")
    confirmed = opts.pop("confirm_synthetic_live")
    cfg = RunConfig(**opts)
    settings = Settings.load() if confirmed else None
    results = []
    for name in list(AXES) if axis == "all" else [axis]:
        groups = benchmark_v3(
            cfg,
            axis=name,
            settings=settings,
            confirmed=confirmed,
            progress=lambda n, t, label=name: print(label, n, t, flush=True),
        )
        for group in groups:
            group["axis"] = name
            print(group["summary"])
            print([(r["id"], r["failed_checks"]) for r in group["rows"] if not r["passed"]])
            results.append(group)
    if output:
        if output.is_symlink() or (output.exists() and output.stat().st_nlink != 1):
            raise ValueError("拒绝链接")
        output.write_text(json.dumps(results, ensure_ascii=False), "utf8")
