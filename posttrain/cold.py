"""Qwen2.5-0.5B 的 CPU 单步工具 SFT。完全本地，只使用审核通过的规则示范。"""

import argparse
import hashlib
import json
import os
import random
from pathlib import Path
from uuid import UUID, uuid4

from .data import digest
from .run import loss

MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
REV = "7ae557604adf67be50417f59c2c2f167def9a775"
HASH = {
    "config.json": "18e18afcaccafade98daf13a54092927904649e1dd4eba8299ab717d5d94ff45",
    "tokenizer_config.json": "5b5d4f65d0acd3b2d56a35b56d374a36cbc1c8fa5cf3b3febbbfabf22f359583",
    "tokenizer.json": "c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539",
    "model.safetensors": "fdf756fa7fcbe7404d5c60e26bff1a0c8b8aa1f72ced49e7dd0210fe288fb7fe",
}


def verify(folder, fetch=False):
    from shutil import copyfileobj
    from urllib.request import urlopen

    for name, expected in HASH.items():
        p = folder / name
        if not p.exists() and fetch:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / (uuid4().hex + ".partial")
            with (
                urlopen(
                    f"https://huggingface.co/{MODEL}/resolve/{REV}/{name}?download=true", timeout=90
                ) as response,
                tmp.open("xb") as f,
            ):
                copyfileobj(response, f)
            with tmp.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                    raise ValueError("下载校验失败")
            tmp.rename(p)
        with p.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError("模型文件不匹配")


def read_data(folder):
    m = json.loads((folder / "manifest.json").read_text("utf8"))
    if m["source"] != "rules":
        raise ValueError("只允许本地规则示范")
    groups = []
    prompts = set()
    for split in ["train", "dev"]:
        rows = [json.loads(s) for s in (folder / (split + ".jsonl")).read_text("utf8").splitlines()]
        raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        if not rows or hashlib.sha256(raw).hexdigest() != m["hashes"][split]:
            raise ValueError("冷启动数据不完整")
        if any(m["episodes"].get(x["task"]) != x["episode"] for x in rows):
            raise ValueError("缺失原始轨迹")
        for x in rows:
            prompt = json.dumps(x["messages"][:2], sort_keys=True)
            if prompt in prompts:
                raise ValueError("重复提示")
            prompts.add(prompt)
        groups.append(rows)
    for key in ["family", "episode"]:
        if {r[key] for r in groups[0]} & {r[key] for r in groups[1]}:
            raise ValueError("训练和开发来源重叠")
    return groups


def encode(tok, x):
    msgs = x["messages"]
    if [m["role"] for m in msgs] != ["system", "user", "assistant"]:
        raise ValueError("角色错误")
    prompt = tok.apply_chat_template(msgs[:2], tokenize=False, add_generation_prompt=True)
    full = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=False).rstrip("\n")
    ids = tok.encode(full, add_special_tokens=False)
    prefix = tok.encode(prompt, add_special_tokens=False)
    target = tok.decode(ids[len(prefix) :])
    if (
        ids[: len(prefix)] != prefix
        or not target.startswith("<tool_call>")
        or not target.endswith("</tool_call><|im_end|>")
        or len(ids) > 1024
    ):
        raise ValueError("模板或上下文异常")
    if target.count("<tool_call>") != len(msgs[-1]["tool_calls"]):
        raise ValueError("并行调用丢失")
    return dict(input_ids=ids, labels=[-100] * len(prefix) + ids[len(prefix) :], prefix=len(prefix))


def epoch_order(rows, rng, staged=False):
    """分阶段实验只在阶段内随机打乱，基线仍全局重排。"""
    rng.shuffle(rows)
    if staged:
        if {row.get("phase") for row in rows} != {1, 2, 3, 4}:
            raise ValueError("需要四阶段训练数据")
        rows.sort(key=lambda row: row["phase"])


def main():
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--run-id", type=UUID, help="由对照实验分配的独立运行编号")
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--staged", action="store_true", help="按四个阶段训练，阶段内部随机重排")
    p.add_argument("--threads", type=int, choices=range(1, 9), default=5)
    p.add_argument("--seed", type=int, default=611)
    p.add_argument("--epochs", type=int, choices=range(1, 5), default=1)
    a = p.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    torch.set_num_threads(a.threads)
    torch.manual_seed(a.seed)
    base = Path(".labmate/students") / REV
    verify(base, a.fetch)
    tokenizer = AutoTokenizer.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    train, dev = (
        [dict(encode(tokenizer, x), phase=x.get("phase")) for x in split]
        for split in read_data(a.data)
    )
    out = Path(".labmate/cold-runs") / (a.run_id or uuid4()).hex
    out.mkdir(parents=True)
    print(out, len(train), len(dev), flush=True)
    model = AutoModelForCausalLM.from_pretrained(
        base,
        local_files_only=True,
        trust_remote_code=False,
        use_safetensors=True,
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
    )
    model = get_peft_model(
        model,
        LoraConfig(
            r=8,
            lora_alpha=16,
            lora_dropout=0,
            task_type="CAUSAL_LM",
            target_modules=["q_proj", "v_proj", "o_proj", "down_proj"],
            layers_to_transform=[22, 23],
        ),
    )
    params = {n: v for n, v in model.named_parameters() if v.requires_grad}
    if not params or any("lora_" not in n for n in params):
        raise ValueError("冻结参数异常")
    opt = torch.optim.AdamW(params.values(), lr=0.0005, weight_decay=0)
    report = dict(
        model=MODEL,
        revision=REV,
        seed=a.seed,
        source="rules",
        epochs=a.epochs,
        train=len(train),
        dev=len(dev),
        manifest=digest(a.data / "manifest.json"),
        trainable=sum(v.numel() for v in params.values()),
        steps=[],
    )

    def evaluate():
        model.eval()
        total = 0
        value = 0
        with torch.no_grad():
            for row in dev:
                count = len(row["labels"]) - row["prefix"]
                total += count
                value += loss(model, row).item() * count
        return value / total

    report["staged"] = a.staged
    report["dev_before"] = evaluate()
    print("dev_before", report["dev_before"], flush=True)
    rng = random.Random(a.seed)
    for epoch in range(a.epochs):
        epoch_order(train, rng, a.staged)
        model.train()
        for i, row in enumerate(train):
            opt.zero_grad(set_to_none=True)
            value = loss(model, row)
            value.backward()
            norm = torch.nn.utils.clip_grad_norm_(list(params.values()), 1, error_if_nonfinite=True)
            opt.step()
            report["steps"].append([value.item(), norm.item()])
            if i % 8 == 7:
                print(epoch, i + 1, value.item(), flush=True)
        model.save_pretrained(
            out / f"adapter-{epoch + 1}", safe_serialization=True, save_embedding_layers=False
        )
    report["dev_after"] = evaluate()
    report["supervised"] = sum(len(x["labels"]) - x["prefix"] for x in train)
    report["tokens"] = sum(len(x["labels"]) for x in train)
    report["delta"] = max(v.detach().abs().max().item() for k, v in params.items() if "lora_B" in k)
    if not report["delta"]:
        raise ValueError("未更新适配器")
    model.load_adapter(
        out / f"adapter-{a.epochs}",
        adapter_name="restored",
        is_trainable=False,
        local_files_only=True,
    )
    model.set_adapter("restored")
    report["reload_loss"] = loss(model.eval(), dev[0]).item()
    model.set_adapter("default")
    report["reference_loss"] = loss(model.eval(), dev[0]).item()
    if abs(report["reference_loss"] - report["reload_loss"]) > 1e-5:
        raise ValueError("复载不一致")
    (out / "metrics.json").write_text(json.dumps(report, indent=2, allow_nan=False), "utf8")
    print({k: v for k, v in report.items() if k != "steps"})


if __name__ == "__main__":
    main()
