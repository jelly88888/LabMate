"""按来源独立复核多轮 SFT 文件。仅离线加载分词器，禁止把规则样本当作教师。"""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from uuid import uuid4

from .data import MODEL, REV, digest, encode, read, tokenizer


def rules(folder):
    manifest = json.loads((folder / "manifest.json").read_text("utf8"))
    if manifest["source"] != "rules" or manifest["version"] != "lab61.1" or manifest["near"]:
        raise ValueError("规则数据未经审核")

    def checked(name):
        file = folder / (name + ".jsonl")
        if digest(file) != manifest["files"][name]:
            raise ValueError("文件校验失败")
        return [json.loads(s) for s in file.read_text("utf8").splitlines()]

    audit = checked("audit")
    if dict(Counter(x["split"] + "_" + x["tier"] for x in audit)) != manifest["counts"]:
        raise ValueError("审计计数不符")
    allowed = {
        (x["hash"], x["task"], x["source"]): x["split"] for x in audit if x["tier"] == "eligible"
    }
    groups = {}
    for name in ("train", "dev"):
        items = checked(name)
        if not items or len(items) != manifest["rows"][name]:
            raise ValueError("样本数量不正确")
        for r in items:
            if (
                r["source"] != "rules"
                or allowed.get((r["episode_hash"], r["task_id"], r["source"])) != name
            ):
                raise ValueError("样本来源或划分错误")
        groups[name] = items
    return groups


def signature(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def inspect_repair(row):
    """错误历史只作条件。必须有失败回执，且只训练最后一次成功的纠正。"""
    messages = row["messages"]
    if (
        row["source"] != "teacher"
        or len(messages) < 6
        or row["loss_mask"] != [0] * (len(messages) - 2) + [1, 0]
        or [m["role"] for m in messages[-4:]] != ["assistant", "tool", "assistant", "tool"]
    ):
        raise ValueError("纠错监督范围错误")
    before, failed, after, ok = messages[-4:]
    for action, result in ((before, failed), (after, ok)):
        if (
            len(action["tool_calls"]) != 1
            or result["tool_call_id"] != action["tool_calls"][0]["id"]
        ):
            raise ValueError("纠错回执错位")
    if (
        json.loads(failed["content"])["ok"] is not False
        or json.loads(ok["content"])["ok"] is not True
    ):
        raise ValueError("需要真实失败和成功回执")
    f = after["tool_calls"][0]["function"]
    name = f["name"]
    if name not in {"search_knowledge", "inspect_code"} or name not in {
        t["function"]["name"] for t in row["tools"]
    }:
        raise ValueError("未知纠错目标")
    return [name], [(signature(messages[:-2]), signature([name, json.loads(f["arguments"])]))]


def inspect_segment(r):
    """最后一版草稿的每项引用必须由随后的真实校验工具确认。"""
    if r.get("training_kind") == "repair":
        return inspect_repair(r)
    names = {x["function"]["name"] for x in r["tools"]}
    actions = []
    pending = {}
    draft = None
    validated = False
    context = []
    decisions = []
    for m, bit in zip(r["messages"], r["loss_mask"], strict=True):
        role = m["role"]
        if bit != int(role == "assistant"):
            raise ValueError("监督范围错误")
        if role == "assistant":
            if pending:
                raise ValueError("缺少工具反馈")
            calls = []
            for c in m["tool_calls"]:
                name = c["function"]["name"]
                if name not in names or c["id"] in pending:
                    raise ValueError("非法工具或重复调用编号")
                pending[c["id"]] = name
                actions.append(name)
                calls.append([name, json.loads(c["function"]["arguments"])])
            decisions.append((signature(context), signature(calls)))
            context.append(calls)
        elif role == "tool":
            name = pending.pop(m["tool_call_id"], None)
            result = json.loads(m["content"])
            if not name or result["ok"] is not True:
                raise ValueError("工具回执无效")
            data = result["data"]
            if name == "generate_draft":
                draft = data["draft"]
                validated = False
                if not draft or any(not x["evidence_ids"] for x in draft):
                    raise ValueError("空草稿或无引用结论")
            if name == "validate_citations":
                cites = {e for x in (draft or []) for e in x["evidence_ids"]}
                if not cites or not cites.issubset(data["valid_ids"]):
                    raise ValueError("引用未覆盖")
                validated = True
            context.append([role, result])
        else:
            context.append([role, m["content"]])
    if pending or not validated or actions[-1] not in {"ask_user", "validate_citations"}:
        raise ValueError("终止或引用检查不完整")
    return actions, decisions


def mask_decisions(row, decisions, known):
    """只监督上下文首次出现的动作。保留完整回合供后续位置注意。"""
    mask = list(row["loss_mask"])
    indices = [i for i, bit in enumerate(mask) if bit]
    for i, (context, target) in zip(indices, decisions, strict=True):
        if context in known:
            if known[context] != target:
                raise ValueError("相同可见上下文存在不同目标，请复核")
            mask[i] = 0
        else:
            known[context] = target
    if not any(mask):
        raise ValueError("无独立监督位置")
    return {**row, "loss_mask": mask}


def audit(groups, tok, limit=12288, destination=None):
    seen = set()
    families = {}
    prompts = {}
    results = {}
    known = {}
    if destination:
        destination.mkdir(parents=True, exist_ok=False)
    for split, rows in groups.items():
        cleaned = []
        masked = 0
        usage = Counter()
        lengths = []
        supervised = 0
        choices = defaultdict(set)
        for r in rows:
            if families.setdefault(r["family"], split) != split:
                raise ValueError("训练与开发主题重叠")
            key = (r["episode_hash"], r["end_turn"])
            if key in seen:
                raise ValueError("重复训练片段")
            seen.add(key)
            actions, decisions = inspect_segment(r)
            usage.update(actions)
            for ctx, target in decisions:
                choices[ctx].add(target)
            if destination:
                if r["source"] != "rules" or split not in {"train", "dev"}:
                    raise ValueError("只允许规则样本导出")
                r = mask_decisions(r, decisions, known)
                masked += len(decisions) - sum(r["loss_mask"])
                cleaned.append(r)
            vec = encode(tok, r, limit)
            lengths.append(len(vec["input_ids"]))
            supervised += sum(x != -100 for x in vec["labels"])
        prompts[split] = set(choices)
        results[split] = dict(
            rows=len(rows),
            families=len({r["family"] for r in rows}),
            tools=dict(usage),
            longest=max(lengths),
            tokens=sum(lengths),
            supervised=supervised,
            distinct_contexts=len(choices),
            multiple_targets=sum(len(v) > 1 for v in choices.values()),
        )
        if destination:
            path = destination / (split + ".jsonl")
            with path.open("x", encoding="utf8", newline="\n") as f:
                for row in cleaned:
                    f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            results[split].update(masked=masked, sha256=digest(path))
    return dict(splits=results, shared_contexts=len(set.intersection(*prompts.values())))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rules", type=Path, required=True)
    p.add_argument("--teachers", type=Path)
    p.add_argument("--tokenizer", type=Path, default=Path(".labmate/qwen-tokenizer"))
    a = p.parse_args()
    tok = tokenizer(a.tokenizer)
    out = Path(".labmate/audit") / uuid4().hex
    report = dict(
        model=MODEL,
        revision=REV,
        rules=audit(rules(a.rules), tok, destination=out / "rules"),
        rules_manifest=digest(a.rules / "manifest.json"),
    )
    if a.teachers:
        report["teacher"] = audit({s: read(a.teachers, s) for s in ("train", "validation")}, tok)
        report["teacher_manifest"] = digest(a.teachers / "manifest.json")
    (out / "report.json").write_text(json.dumps(report, indent=2), "utf8")
    print(out, report)


if __name__ == "__main__":
    main()
