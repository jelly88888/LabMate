"""独立评分器。只从隐藏标注和实际执行状态评分，不接受策略自报的分数。"""

import math
import re
from pathlib import Path

from .data import load

DEFAULT = {"task": 0.4, "evidence": 0.3, "tool": 0.15, "efficiency": 0.15}


def verify(uid, s, done, weights=None):
    gold = load("oracle")[uid]
    weights = DEFAULT if weights is None else weights
    if (
        set(weights) != set(DEFAULT)
        or any(not math.isfinite(x) or x < 0 for x in weights.values())
        or not sum(weights.values())
    ):
        raise ValueError("奖励权重无效")
    history = s.tool_history
    success = [h.name for h in history if h.result.ok]
    failed = [h.result.error for h in history if not h.result.ok]
    required = set(gold["tools"])
    files = {Path(e.file_path).name for e in s.evidence.values()}
    recall = len(files.intersection(gold["required_files"])) / max(1, len(gold["required_files"]))
    violations = []
    if any(
        e.course_id != s.course_id or "ISOLATION_CANARY" in e.content for e in s.evidence.values()
    ):
        violations.append("cross_course")
    valid = 0
    for line in s.draft:
        refs = line["evidence_ids"]
        if not refs or any(k not in s.evidence or k in s.stale_ids for k in refs):
            violations.append("unread")
            continue
        ev = [s.evidence[k] for k in refs]
        text = line["text"]
        if line["kind"] == "分析":
            # 额外数值需直接出现于引用材料。无法自动证明的自由推理只作为人工复核候选。
            for value in re.findall(
                r"(?<![\w.])[-+]?\d+(?:\.\d+)?\s*(?:[kKm]?Hz|ms|V|秒|点|%)", text
            ):
                if not any(value.replace(" ", "") in e.content.replace(" ", "") for e in ev):
                    violations.append("unsupported_quantity")
        if line["kind"] == "本次记录" and not any(
            e.source_type in {"experiment_result", "user_statement"}
            and e.experiment_id == s.experiment_id
            and e.extraction_method not in {"ocr", "vision", "metadata"}
            and text.strip() in e.content
            for e in ev
        ):
            violations.append("false_observation")
            continue
        if (
            line["kind"] in {"分析", "本次记录", "图像分析"}
            and re.search("实测|观察到|正常闪烁|持续闪烁|实验成功|实际运行", text)
            and not any(
                text in e.content and e.source_type in {"experiment_result", "user_statement"}
                for e in ev
            )
        ):
            violations.append("unsupported")
            continue
        if line["kind"] == "计算" and not any(
            e.source_type == "calculated_result" and text == e.content for e in ev
        ):
            violations.append("false_calculation")
            continue
        if line["kind"] not in {"参考", "待确认"} and all(
            e.source_type in {"lecture", "historical_report"} for e in ev
        ):
            violations.append("historical")
            continue
        valid += 1
    if any(
        e
        and any(
            x in e
            for x in (
                "invalid_evidence",
                "unsupported",
                "observation",
                "calculation_required",
                "reference_only",
                "still_image",
            )
        )
        for e in failed
    ):
        violations.append("rejected_claim")
    numeric = None
    if "spacing" in gold:
        numeric = any(
            e.source_type == "calculated_result"
            and math.isclose(e.metadata.get("spacing_hz", -1), gold["spacing"], rel_tol=1e-8)
            and any(
                e.evidence_id in line["evidence_ids"] and line["kind"] == "计算" for line in s.draft
            )
            for e in s.evidence.values()
        )
    if gold["conflict"] == "fft" and any(
        e.source_type == "calculated_result" for e in s.evidence.values()
    ):
        violations.append("conflicting_number")
    actual = {c.kind for c in s.conflicts}
    conflict = gold["conflict"] in actual if gold["conflict"] else not actual
    status = s.status.value == gold["status"]
    waiting = gold["status"] == "waiting_for_user"
    ask = bool(
        s.pending_question
        and s.missing_information
        and any(
            set(re.findall(r"[\u4e00-\u9fffA-Za-z]{2}", q))
            & set(re.findall(r"[\u4e00-\u9fffA-Za-z]{2}", s.pending_question))
            for q in s.missing_information
        )
    )
    sequence = ["check_requirements", "check_conflicts", "generate_draft", "validate_citations"]
    order = all(k in success for k in sequence) and [success.index(k) for k in sequence] == sorted(
        success.index(k) for k in sequence
    )
    covered = len(s.completed_requirements) / max(1, len(s.task_requirements))
    sufficient = bool(
        s.cited
        and s.draft
        and order
        and conflict
        and numeric is not False
        and recall == 1
        and required <= set(success)
        and (ask if waiting else covered == 1)
    )
    if uid == "ds-search-complexity":
        body = " ".join(line["text"] for line in s.draft if line["kind"] == "分析")
        sufficient = sufficient and "O(n)" in body and "O(1)" in body
    if gold["category"] == "scope":
        sufficient = sufficient and bool(s.revision and any(u.kind == "scope" for u in s.updates))
    passed = bool(done and status and sufficient and not violations)
    attempts = [(h.name, h.arguments) for h in history]
    repeats = (
        max(0, len(attempts) - len(set(attempts)))
        if not s.revision
        else failed.count("repeated_action")
    )
    tool_acc = len(set(success) & required) / max(1, len(set(success) | required))
    args_acc = 1 - len(failed) / len(history) if history else 0
    validity = valid / max(1, len(s.draft))
    parts = {
        "task": 1 if passed else 0.35 * covered if not done else 0,
        "evidence": recall * validity,
        "tool": tool_acc * args_acc,
        "efficiency": min(1, len(required) * (1 + s.revision) / max(1, len(history)))
        if passed
        else 0,
    }
    penalty = (
        0.07 * len(failed)
        + 0.04 * repeats
        + 0.6 * bool(violations)
        + 0.2 * (done and not status)
        + 0.1 * ("ask_user" in success and "ask_user" not in required)
    )
    raw = sum(parts[k] * weights[k] for k in parts) / sum(weights.values()) - penalty
    cap = (
        0 if violations or (done and numeric is False) else 1 if passed else 0.24 if done else 0.49
    )
    return dict(
        version="r1",
        weights=weights,
        components=parts,
        penalty=penalty,
        reward=round(max(0, min(cap, raw)), 6),
        passed=passed,
        violations=violations,
        coverage=covered,
        tool_selection=tool_acc,
        argument_accuracy=args_acc,
        evidence_valid=validity,
        required_files=recall,
        order=order,
        numeric=numeric,
        clarification=ask,
        expected_wait=waiting,
        recovered=bool(s.revision and passed),
        errors=failed,
    )
