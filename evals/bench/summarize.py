"""从三组本地完整 JSON 抽取脱敏可复核摘要，不导出任何真实模型数据。"""

import json
from pathlib import Path

from labmate.bench import DATA, RunConfig, metrics, samples


def summarize():
    deck = {r["id"]: r for r in samples(RunConfig(split="all", limit=150))}

    def load(name, provider):
        groups = json.loads((Path(".labmate") / (name + ".json")).read_text("utf8"))
        for group in groups:
            assert group["config"]["provider"] == provider and not group["config"]["judge"]
            assert all(r["sample"] == deck[r["id"]] for r in group["rows"])
            assert group["summary"] == metrics(group["rows"])
        return groups

    result = load("bench-v3", "offline")[0]
    rows = result.pop("rows")
    result["splits"] = {
        split: metrics([row for row in rows if row["sample"]["split"] == split])
        for split in ("dev", "validation", "holdout")
    }
    result["samples"] = [
        {k: v for k, v in r.items() if k not in {"article", "trace", "sample", "sources"}}
        for r in rows
    ]
    failed = [r for r in rows if not r["passed"]]
    for r in failed:
        r["trace"] = [
            {
                k: v
                for k, v in step.items()
                if k
                in {
                    "event",
                    "step",
                    "execution_time",
                    "state",
                    "tool_call_id",
                    "tool_name",
                    "tool_result",
                    "error",
                    "evidence_ids",
                    "status",
                }
            }
            for step in r["trace"]
        ]
    result["bad_cases"] = failed
    for output, name, provider in [("mock", "mock", "mock"), ("ablations", "ablations", "offline")]:
        groups = load(name, provider)
        for group in groups:
            group["ids"] = [r["id"] for r in group.pop("rows")]
        result[output] = groups
    (DATA / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", "utf8"
    )


if __name__ == "__main__":
    summarize()
