"""用真实模板检查监督位置。CPU 冒烟使用随机微型模型，正式训练只认本地权重。"""

import argparse
import json
import math
import os
import random
from pathlib import Path
from uuid import uuid4

from . import checkpoint
from .data import MODEL, REV, dataset, digest, read, tokenizer


def stats(rows):
    lengths = [len(x["input_ids"]) for x in rows]
    return dict(
        samples=len(rows),
        tokens=sum(lengths),
        longest=max(lengths, default=0),
        supervised=sum(v != -100 for row in rows for v in row["labels"]),
    )


def compact(rows):
    # 只在随机 CPU 模型压缩未用词表，保持 token 间相等关系和监督边界。
    vocab = sorted({i for r in rows for i in r["input_ids"]})
    mapping = {i: j for j, i in enumerate(vocab)}
    for r in rows:
        for k in ("input_ids", "labels"):
            r[k] = [mapping[i] if i != -100 else -100 for i in r[k]]
    return vocab


def tiny(size, limit, seed):
    import torch
    from transformers import Qwen3_5ForCausalLM, Qwen3_5TextConfig

    torch.manual_seed(seed)
    config = Qwen3_5TextConfig(
        vocab_size=size,
        hidden_size=32,
        intermediate_size=64,
        num_hidden_layers=1,
        num_attention_heads=2,
        num_key_value_heads=1,
        layer_types=["full_attention"],
        head_dim=16,
        max_position_embeddings=limit,
        pad_token_id=None,
        eos_token_id=None,
        bos_token_id=None,
        rope_parameters=dict(
            rope_type="default",
            rope_theta=10000.0,
            partial_rotary_factor=1.0,
            mrope_section=[2, 3, 3],
            mrope_interleaved=True,
        ),
    )
    config._attn_implementation = "sdpa"
    return Qwen3_5ForCausalLM(config)


def attach(base):
    from peft import LoraConfig, get_peft_model

    config = LoraConfig(
        task_type="CAUSAL_LM",
        r=8,
        lora_alpha=16,
        lora_dropout=0,
        target_modules=r".*(?:^|\.)layers\.\d+\.(?:self_attn\.(?:q_proj|k_proj|v_proj|o_proj)|mlp\.(?:gate_proj|up_proj|down_proj))",
    )
    model = get_peft_model(base, config)
    params = {k: v for k, v in model.named_parameters() if v.requires_grad}
    if not params or not all("lora_" in k and "visual" not in k for k in params):
        raise ValueError("发现非预期训练参数")
    return model, params


def inspect_architecture(folder):
    """只构造 meta 张量，在不读取任何模型分片的条件下核对模块名和参数量。"""
    import torch
    from transformers import AutoConfig, AutoModelForImageTextToText

    config = AutoConfig.from_pretrained(folder, local_files_only=True, trust_remote_code=False)
    with torch.device("meta"):
        base = AutoModelForImageTextToText.from_config(config, trust_remote_code=False)
        count = sum(p.numel() for p in base.parameters())
        model, params = attach(base)
        if any(not p.is_meta for p in model.parameters()):
            raise RuntimeError("意外分配了参数")
    return dict(
        architecture=type(base).__name__,
        base_parameters=count,
        adapter_parameters=sum(p.numel() for p in params.values()),
        projections=sum("lora_B" in k for k in params),
        device="meta",
    )


def verify_weights(folder):
    import hashlib

    index = folder / "model.safetensors.index.json"
    if digest(index) != "77042094076611b69791a610065f28b7013b8c621795fa86ddccc8bac7d1b9df":
        raise ValueError("权重索引与指定 revision 不符")
    parts = json.loads(Path(__file__).with_name("weights.json").read_text("utf8"))
    if set(json.loads(index.read_text("utf8"))["weight_map"].values()) != set(parts):
        raise ValueError("分片清单不完整")
    for name, expected in parts.items():
        with (folder / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError("模型分片不一致 " + name)


def local_base(args):
    import torch
    from transformers import AutoModelForImageTextToText

    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("正式训练需要已授权的 BF16 CUDA 设备")
    folder = args.base
    if not folder or folder.name != REV:
        raise ValueError("需要指定固定 revision 的本地快照目录")
    tokenizer(folder)
    verify_weights(folder)
    opts = dict(
        local_files_only=True,
        trust_remote_code=False,
        use_safetensors=True,
        dtype=torch.bfloat16,
        device_map={"": 0},
    )
    if args.mode == "qlora":
        from transformers import BitsAndBytesConfig

        opts["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True,
        )
    return AutoModelForImageTextToText.from_pretrained(folder, **opts)


def loss(model, row):
    """只投影待预测的助手位置，避免创建整段 8k × 全词表 logits。"""
    import torch

    device = model.get_input_embeddings().weight.device
    ids = torch.tensor([row["input_ids"]], device=device)
    target = torch.tensor(row["labels"], device=device)
    pos = torch.where(target != -100)[0]
    if not len(pos) or pos[0] == 0:
        raise ValueError("非法监督起点")
    logits = model(
        input_ids=ids, attention_mask=torch.ones_like(ids), use_cache=False, logits_to_keep=pos - 1
    ).logits[0]
    return torch.nn.functional.cross_entropy(logits.float(), target[pos])


def indices(size, step, accumulation, seed):
    """按轮次重建相同遍历顺序。断点恢复不依赖上次迭代器。"""
    result = []
    for pos in range(step * accumulation, (step + 1) * accumulation):
        epoch, index = divmod(pos, size)
        order = list(range(size))
        random.Random(seed + epoch).shuffle(order)
        result.append(order[index])
    return result


def fit(args, train, valid, out):
    import torch
    from peft import PeftModel, prepare_model_for_kbit_training

    smoke = args.mode == "smoke"
    torch.set_num_threads(4)
    torch.manual_seed(args.seed)
    if smoke:
        vocab = compact(train + valid)
        (out / "vocab.json").write_text(json.dumps(vocab), "utf8")
        base = tiny(len(vocab), args.limit, args.seed)
    else:
        base = local_base(args)
        if args.mode == "qlora":
            base = prepare_model_for_kbit_training(base)
        base.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        base.enable_input_require_grads()
    model, params = attach(base)
    sample = next(v for k, v in params.items() if "lora_B" in k)
    initial = sample.detach().clone()
    opt = torch.optim.AdamW(params.values(), lr=args.lr, weight_decay=0)

    def evaluate(net, rows):
        net.eval()
        with torch.no_grad():
            n = stats(rows)["supervised"]
            return sum(loss(net, x).item() * stats([x])["supervised"] for x in rows) / n

    initial_loss = evaluate(model, train)
    initial_val = evaluate(model, valid)
    config = checkpoint.signature(args)
    trace = checkpoint.restore(args.resume, params, opt, config, args.steps) if args.resume else []
    for i in range(len(trace), args.steps):
        model.train()
        opt.zero_grad(set_to_none=True)
        rows = [train[j] for j in indices(len(train), i, args.accumulation, args.seed)]
        total = stats(rows)["supervised"]
        value = 0.0
        for row in rows:
            piece = loss(model, row) * (stats([row])["supervised"] / total)
            piece.backward()
            value += piece.item()
        norm = torch.nn.utils.clip_grad_norm_(list(params.values()), 1, error_if_nonfinite=True)
        opt.step()
        event = dict(step=i + 1, loss=value, grad_norm=norm.item(), supervised=total)
        trace.append(event)
        if args.save_every and (i + 1) % args.save_every == 0:
            checkpoint.save(out, params, opt, config, trace)
        print(event, flush=True)
    end = evaluate(model, train)
    val = evaluate(model, valid)
    change = (sample - initial).abs().max().item()
    if not change or not all(math.isfinite(x) for x in [end, val, change]):
        raise RuntimeError("参数更新无效")
    model.save_pretrained(out / "adapter", safe_serialization=True, save_embedding_layers=False)
    reloaded = None
    if smoke:
        restored = PeftModel.from_pretrained(
            tiny(len(vocab), args.limit, args.seed), out / "adapter", local_files_only=True
        )
        reloaded = evaluate(restored, valid)
        if abs(reloaded - val) > 1e-5 or end >= initial_loss:
            raise ValueError("未通过小样本拟合或适配器复载检查")
    return dict(
        training=config,
        resumed=bool(args.resume),
        trainable=sum(v.numel() for v in params.values()),
        total=sum(v.numel() for v in model.parameters()),
        adapter_change=change,
        loss_before=initial_loss,
        loss_after=end,
        val_before=initial_val,
        val_after=val,
        reload_val=reloaded,
        steps=trace,
        peak_cuda=torch.cuda.max_memory_allocated() if not smoke else None,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["audit", "smoke", "lora", "qlora"])
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--tokenizer", type=Path, default=Path(".labmate/qwen-tokenizer"))
    p.add_argument("--fetch-tokenizer", action="store_true")
    p.add_argument("--base", type=Path)
    p.add_argument("--confirm-training-rights-and-compute", action="store_true")
    p.add_argument("--steps", type=int, default=8, help="目标总步数，包含恢复前的步数")
    p.add_argument("--lr", type=float)
    p.add_argument("--save-every", type=int, default=0)
    p.add_argument("--resume", type=Path)
    p.add_argument("--accumulation", type=int, default=1)
    p.add_argument("--limit", type=int, default=12288)
    p.add_argument("--seed", type=int, default=601)
    a = p.parse_args()
    if a.mode in ("lora", "qlora") and not a.confirm_training_rights_and_compute:
        p.error("请核实训练许可、权重和算力授权")
    if not 1 <= a.steps <= 100000 or not 128 <= a.limit <= 262144:
        p.error("训练参数超出范围")
    if a.lr is None:
        a.lr = 0.01 if a.mode == "smoke" else 0.0001
    if not (0 < a.lr <= 0.1 and 1 <= a.accumulation <= 64 and 0 <= a.save_every <= a.steps):
        p.error("学习率、梯度累积或保存周期无效")
    if a.mode == "audit" and (a.resume or a.save_every):
        p.error("审计模式不读写断点")
    if a.resume:
        checkpoint.metadata(a.resume, checkpoint.signature(a), a.steps)
    os.environ["HF_HUB_OFFLINE"] = "1"
    tok = tokenizer(a.tokenizer, a.fetch_tokenizer)
    if a.mode == "smoke":
        raw = read(a.data, "offline")
        families = sorted({r["family"] for r in raw})
        rows = dataset(a.data, "offline", tok, a.limit)
        train = [x for r, x in zip(raw, rows, strict=True) if r["family"] != families[-1]]
        valid = [x for r, x in zip(raw, rows, strict=True) if r["family"] == families[-1]]
    else:
        train = dataset(a.data, "train", tok, a.limit)
        valid = dataset(a.data, "validation", tok, a.limit)
    if not train or not valid:
        raise ValueError("缺少训练或独立验证族")
    out = Path(".labmate/sft") / uuid4().hex
    out.mkdir(parents=True)
    report = dict(
        mode=a.mode,
        tokenizer=MODEL,
        revision=REV,
        seed=a.seed,
        limit=a.limit,
        manifest=digest(a.data / "manifest.json"),
        train=stats(train),
        validation=stats(valid),
    )
    print(out, report, flush=True)
    if a.mode == "audit":
        report["meta"] = inspect_architecture(a.tokenizer)
    else:
        report["base"] = "random-tiny-qwen3_5-text" if a.mode == "smoke" else MODEL
        report.update(fit(a, train, valid, out))
    (out / "metrics.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", "utf8")
    print(report)


if __name__ == "__main__":
    main()
