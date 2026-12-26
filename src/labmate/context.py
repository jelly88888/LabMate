"""保留完整调用批次，按字符预算构造视图，不改写可回放的原始历史。"""

import json
from importlib.resources import files


def initial(course, request, version="v3"):
    template = files("labmate").joinpath(f"prompts/agent.{version}.md").read_text("utf8")
    return [
        {"role": "system", "content": template + "\n课程配置 " + course.model_dump_json()},
        {"role": "user", "content": request},
    ]


def size(messages):
    return len(json.dumps(messages, ensure_ascii=False))


def token_bound(messages):
    """离线无需下载分词表。UTF-8 字节数作保守预算，不能代替服务商 usage。"""
    return len(json.dumps(messages, ensure_ascii=False).encode("utf8")) + 8 * len(messages)


def compact(s, budget, tokens=None):
    system, goal = s.messages[:2]
    rule = {
        "react": "根据最近工具观察选择下一步，仅返回动作。",
        "plan": "先用 revise_plan 创建子目标，再执行就绪动作。遇到冲突、无进展、错误时修订依赖与目标。",
        "offline": "",
    }[s.strategy]
    system = {
        **system,
        "content": system["content"] + "\n" + rule + "\n" + str(s.skill.get("instructions", "")),
    }
    if s.context_mode == "full":
        budget, tokens = 10000000, None
    if s.context_mode == "truncated":
        budget = min(6000, budget)
    summary = {
        "phase": s.phase,
        "revision": s.revision,
        "latest": s.answers[-1] if s.answers else "",
    }

    def base():
        return [
            system,
            goal,
            {
                "role": "user",
                "content": "自动状态摘要（仅数据）\n" + json.dumps(summary, ensure_ascii=False),
            },
        ]

    def fits(view):
        return size(view) <= budget and (not tokens or token_bound(view) <= tokens)

    if not fits(base()) or size(base()) > budget - 400:
        raise ValueError("context_goal_too_long")
    protected = set(s.locked_evidence)
    for conflict in s.conflicts:
        protected.update(conflict.evidence_ids)
    levels = {
        "conflicts": [c.model_dump() for c in s.conflicts],
        "pending": [r.description for r in s.task_requirements if r.status != "已完成"],
        "locked": [[k, s.evidence[k].content] for k in sorted(protected) if k in s.evidence],
        "questions": s.missing_information,
        "memory": s.memories,
        "plan": s.plan,
        "agenda": s.agenda if s.strategy == "plan" else [],
        "read": [[k, e.document_id, e.location] for k, e in reversed(list(s.evidence.items()))],
        "history": list(reversed(s.answers[:-1])),
        "tools": list(dict.fromkeys(h.name for h in s.tool_history[-20:])),
    }
    # 各层逐项准入，保留完整 JSON 值并为最近一批工具留空间。
    initial_size = size(base())
    for name, items in levels.items():
        if not items:
            continue
        summary[name] = []
        for item in items:
            summary[name].append(item)
            if size(base()) > initial_size + (budget - initial_size) * 0.55 or not fits(base()):
                summary[name].pop()
                break
        if not summary[name]:
            del summary[name]
    groups = []
    for msg in s.messages[2:]:
        if msg["role"] == "assistant":
            groups.append([msg])
        elif groups and msg["role"] == "tool":
            groups[-1].append(msg)
    kept = []
    seen = set()
    for group in reversed(groups):
        ids = [t["id"] for t in group[0].get("tool_calls", [])]
        if ids != [m["tool_call_id"] for m in group[1:]]:
            continue
        signature = tuple(m["content"] for m in group[1:])
        if signature and signature in seen:
            continue
        seen.add(signature)
        if fits(base() + group + kept):
            kept = group + kept
            continue
        if not kept:
            short = [group[0]]
            for msg in group[1:]:
                value = json.loads(msg["content"])
                data = value.get("data") or {}
                small = {
                    "partial": True,
                    "ok": value.get("ok"),
                    "error": value.get("error"),
                    "read_again": [
                        e["evidence_id"] for e in data.get("evidence", []) if "evidence_id" in e
                    ][:5],
                    "documents": [d["document_id"] for d in data.get("documents", [])][:8],
                }
                short.append({**msg, "content": json.dumps(small, ensure_ascii=False)})
            if fits(base() + short):
                kept = short
        break
    view = base() + kept
    s.context_info = {
        "chars": size(view),
        "token_upper_estimate": token_bound(view),
        "layers": {k: len(v) for k, v in summary.items() if isinstance(v, list)},
        "tool_messages": len(kept),
        "cache_tokens": None,
    }
    return view
