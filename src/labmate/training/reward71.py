"""在已重放的 r1 证据及状态断言之上，逐轮核对有效进度与失误恢复。"""

import json
from collections import Counter

from .data import case, dump


def evaluate(record):
    # 仅由控制器在重放通过后调用，保留原始 r1 以兼容历史轨迹。
    score = record["score"]
    spec = case("oracle", record["task_id"])
    required = set(spec["tools"])
    success = set()
    seen = set()
    recoverable = set()
    resolved = set()
    wrong_asks = duplicates = invalid = out_of_order = 0
    valid_wait = False
    for turn in record["steps"]:
        for action, msg in zip(turn["action"], turn["messages"][1:], strict=True):
            name = action["name"]
            result = json.loads(msg["content"])
            if not result["ok"]:
                invalid += 1
                recoverable.add(name)
                continue
            args = json.loads(action["arguments"])
            key = (name, dump(args))
            if key in seen:
                duplicates += 1
            seen.add(key)
            if name in recoverable:
                resolved.add(name)
                recoverable.remove(name)
            # 列表和搜索可交换，读取文件可并行或串行。仅限制有依赖关系的动作。
            deps = {
                "generate_draft": {"check_requirements", "check_conflicts"},
                "validate_citations": {"generate_draft"},
            }
            if not deps.get(name, set()) <= success:
                out_of_order += 1
            if name == "ask_user":
                valid_wait = bool(
                    turn["response"]
                    or (
                        score["expected_wait"]
                        and score["clarification"]
                        and turn is record["steps"][-1]
                    )
                )
                if not valid_wait:
                    wrong_asks += 1
            success.add(name)
        if turn["response"]:
            seen.clear()
            success.clear()
    issues = Counter(
        invalid=invalid, repeated=duplicates, unnecessary_ask=wrong_asks, order=out_of_order
    )
    fatal = bool(record["truncated"] or score["violations"] or score["numeric"] is False)
    passed = bool(
        score["passed"]
        and not fatal
        and not out_of_order
        and not wrong_asks
        and (not score["expected_wait"] or valid_wait)
    )
    progress = len(success & required) / max(1, len(required))
    # 只给未完成轨迹少量真实进度分，不因短轨迹奖励效率。
    parts = dict(score["components"])
    if not passed:
        parts.update(task=0.0, efficiency=0.0)
        parts["tool"] = min(parts["tool"], progress)
    weights = score["weights"]
    weighted = sum(weights[k] * v for k, v in parts.items()) / sum(weights.values())
    penalty = 0.07 * invalid + 0.06 * duplicates + 0.15 * out_of_order + 0.2 * wrong_asks
    correction = 0.035 * min(len(resolved), invalid) if passed else 0.0
    cap = 0.0 if fatal else 1.0 if passed else 0.24
    reward = round(min(cap, max(0.0, weighted - penalty + correction)), 6)
    return dict(
        version="r2",
        reward=reward,
        passed=passed,
        components=parts,
        weights=weights,
        cap=cap,
        issues=dict(issues),
        penalty=penalty,
        recovery_credit=correction,
        clarification=valid_wait,
        violations=score["violations"],
    )
