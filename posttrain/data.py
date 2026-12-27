"""固定目标模型的分词器和聊天模板，模型权重不参与数据检查。"""

import copy
import hashlib
import json
from pathlib import Path

MODEL = "Qwen/Qwen3.8-27B"
REV = "37561816e66b5b9153b1b64c10968c18c1e6f4a0"
HASHES = {
    "config.json": "191e0af232104ed8b65258cf3fb2b842e288008baca7633c11b82a1ac7203aab",
    "tokenizer.json": "0997f410c57a1f4e53b09e4be8f4a172d90edd9564368fb0847030937229b9f3",
    "tokenizer_config.json": "207c03c41a06a9c3b0cc527d8a56115159c1eac6b59a4ffae85b646e773d074e",
    "chat_template.jinja": "af16f654968d47d09a6c604e00370b12dbc21f76456f59c9e98b82e84d9f6375",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tokenizer(folder, fetch=False):
    from transformers import PreTrainedTokenizerFast

    for name, h in HASHES.items():
        p = folder / name
        if not p.exists() and fetch:
            from urllib.request import urlopen

            with urlopen(
                f"https://huggingface.co/{MODEL}/resolve/{REV}/{name}", timeout=120
            ) as resp:
                data = resp.read(40_000_000)
            if hashlib.sha256(data).hexdigest() != h:
                raise ValueError("模型文件不匹配")
            folder.mkdir(parents=True, exist_ok=True)
            with p.open("xb") as f:
                f.write(data)
        if digest(p) != h:
            raise ValueError(f"目标分词器文件变化 {name}")
    return PreTrainedTokenizerFast(
        tokenizer_file=str(folder / "tokenizer.json"),
        chat_template=(folder / "chat_template.jinja").read_text("utf8"),
        eos_token="<|im_end|>",
        pad_token="<|endoftext|>",
    )


def read(folder: Path, split):
    manifest = json.loads((folder / "manifest.json").read_text("utf8"))
    if manifest["schema"] != "labmate.sft.v1" or split not in ("train", "validation", "offline"):
        raise ValueError("数据版本或集合不匹配")

    def checked(name):
        path = folder / (name + ".jsonl")
        spec = manifest["files"][name]
        if digest(path) != spec["sha256"]:
            raise ValueError("数据文件校验失败")
        items = [json.loads(s) for s in path.read_text("utf8").splitlines()]
        if len(items) != spec["rows"]:
            raise ValueError("记录数不符")
        return items

    tier = "offline" if split == "offline" else "approved"
    permitted = {
        (x["hash"], x["task"], x["family"], x["model"], x["source"])
        for x in checked("audit")
        if x["tier"] == tier
    }
    rows = checked(split)
    if len({(x["episode_hash"], x["end_turn"]) for x in rows}) != len(rows):
        raise ValueError("重复训练片段")
    for x in rows:
        if (
            x["schema"] != manifest["schema"]
            or (x["episode_hash"], x["task_id"], x["family"], x["model"], x["source"])
            not in permitted
            or x["source"] not in (("rules", "mock") if split == "offline" else ("teacher",))
            or (
                split != "offline"
                and (x["family"] in manifest["validation_families"]) != (split == "validation")
            )
        ):
            raise ValueError("来源或集合不匹配")
    return rows


def encode(tok, row, limit):
    """对齐官方 generation 区间，只保留工具输出序列及助手结束符。"""
    messages = copy.deepcopy(row["messages"])
    masks = row["loss_mask"]
    targets = []
    pending = []
    for m, mask in zip(messages, masks, strict=True):
        role = m["role"]
        if mask not in (0, 1) or (mask and role != "assistant"):
            raise ValueError("非助手监督")
        if role == "tool":
            if not pending or m["tool_call_id"] != pending.pop(0):
                raise ValueError("工具回执错位")
        elif pending:
            raise ValueError("缺失回执")
        if role == "assistant":
            calls = m["tool_calls"]
            if m.get("content") or not calls or m.get("reasoning_content"):
                raise ValueError("仅支持公开工具动作")
            for c in calls:
                c["function"]["arguments"] = json.loads(c["function"]["arguments"])
                pending.append(c["id"])
            targets.append((mask, [c["function"]["name"] for c in calls]))
        elif role not in ("user", "system", "tool"):
            raise ValueError("角色异常")
    if pending or not targets:
        raise ValueError("回合不完整")
    batch = tok.apply_chat_template(
        messages,
        tools=row["tools"],
        tokenize=True,
        return_dict=True,
        return_assistant_tokens_mask=True,
        enable_thinking=False,
        add_generation_prompt=False,
    )
    ids = batch["input_ids"]
    if len(ids) > limit:
        raise ValueError(f"超过上下文上限 {len(ids)} > {limit}，禁止截断工具调用")
    labels = [-100] * len(ids)
    bits = [0, *batch["assistant_masks"], 0]
    starts = [i for i in range(len(ids)) if bits[i : i + 2] == [0, 1]]
    ends = [i for i in range(1, len(ids) + 1) if bits[i : i + 2] == [1, 0]]
    for start, end, (supervise, names) in zip(starts, ends, targets, strict=True):
        content = tok.decode(ids[start:end])
        if not content.startswith("<think>\n\n</think>\n\n<tool_call>") or not content.endswith(
            "</tool_call><|im_end|>"
        ):
            raise ValueError("模板生成边界发生变化")
        if (
            any("<function=" + n + ">" not in content for n in names)
            or "<tool_response>" in content
        ):
            raise ValueError("工具调用渲染异常")
        if supervise:
            prefix = tok.encode("<think>\n\n</think>\n\n", add_special_tokens=False)
            if ids[start : start + len(prefix)] != prefix:
                raise ValueError("生成前缀与 token 边界不一致")
            start += len(prefix)
            labels[start:end] = ids[start:end]
    if not any(x != -100 for x in labels):
        raise ValueError("无监督目标")
    return {"input_ids": ids, "labels": labels}


def dataset(folder, split, tok, limit):
    return [encode(tok, row, limit) for row in read(folder, split)]
