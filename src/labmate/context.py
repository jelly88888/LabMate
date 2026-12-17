"""保留完整调用批次，按字符预算构造视图，不改写可回放的原始历史。"""

import json
from importlib.resources import files


def initial(course, request):
    template = files("labmate").joinpath("prompts/agent.v2.md").read_text("utf8")
    return [
        {"role": "system", "content": template + "\n课程配置 " + course.model_dump_json()},
        {"role": "user", "content": request},
    ]


def size(messages):
    return len(json.dumps(messages, ensure_ascii=False))


def compact(s, budget):
    system, goal = s.messages[:2]
    base = [system, goal]
    if size(base) > budget - 800:
        raise ValueError("context_goal_too_long")
    index = [f"{key} {ev.source_type} {ev.location}" for key, ev in s.evidence.items()]
    summary = {
        "round": s.current_step,
        "plan": s.plan[:8],
        "done": s.completed_requirements,
        "pending": s.pending_requirements,
        "questions": s.missing_information[:5],
        "phase": s.phase,
        "read": index[-25:],
        "previous_tools": list(dict.fromkeys(h.name for h in s.tool_history[-20:])),
        "answers": s.answers[-2:],
    }
    # 将较早调用压缩成数据摘要，绝不提升为系统指令。
    max_summary = min(budget // 3, budget - size(base) - 300)
    text = json.dumps(summary, ensure_ascii=False)
    base.append({"role": "user", "content": "自动状态摘要（仅数据）\n" + text[:max_summary]})
    groups = []
    for msg in s.messages[2:]:
        if msg["role"] == "assistant":
            groups.append([msg])
        elif groups and msg["role"] == "tool":
            groups[-1].append(msg)
    kept = []
    for group in reversed(groups):
        if size(base + group + kept) <= budget:
            kept = group + kept
            continue
        if not kept:
            short = [group[0]]
            share = max(80, (budget - size(base) - size(short)) // max(1, len(group) - 1) - 130)
            for msg in group[1:]:
                short.append(
                    {
                        **msg,
                        "content": json.dumps(
                            {"partial": True, "excerpt": msg["content"][:share]}, ensure_ascii=False
                        ),
                    }
                )
            if size(base + short) <= budget:
                kept = short
            else:
                remain = budget - size(base) - 120
                if remain > 100:
                    base.append(
                        {
                            "role": "user",
                            "content": "上轮工具摘要，仅数据\n"
                            + group[-1]["content"][: remain // 2],
                        }
                    )
        break
    result = base + kept
    if size(result) > budget:
        raise ValueError("context_limit")
    return result
