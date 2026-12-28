"""对原生工具调用做受约束的逐 token 选择。仅在存在多个合法后继时调用模型。"""

import argparse
import hashlib
import json
import os
import sys
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from .cold import MODEL, REV, verify
from .cold_eval import calls
from .data import digest
from .shared import Budget, selected


def local_ids(row):
    """在本轮可见候选内双射。只改 document_id，候选数、并行顺序和其他参数保持不变。"""
    # 单文件与并行候选可共享同一动作字典。分别复制，避免在第二次访问时给别名再编号。
    view = [[deepcopy(action) for action in batch] for batch in row["options"]]
    mapping = {}
    for actions in view:
        for a in actions:
            args = a["arguments"]
            if "document_id" in args:
                key = args["document_id"]
                args["document_id"] = mapping.setdefault(key, "F" + str(len(mapping) + 1))
    return {**row, "options": view}, {v: k for k, v in mapping.items()}


def resolve(actions, reverse):
    for a in actions:
        args = a["arguments"]
        if "document_id" in args:
            args["document_id"] = reverse[args["document_id"]]
    return actions


def render(tok, row):
    choices = []
    for actions in row["options"]:
        msg = dict(
            role="assistant",
            content=None,
            tool_calls=[dict(type="function", function=a) for a in actions],
        )
        text = tok.apply_chat_template(
            [*row["messages"], msg], tokenize=False, add_generation_prompt=False
        ).rstrip("\n")
        tokens = tok.encode(text, add_special_tokens=False)
        if len(tokens) > 1024:
            raise ValueError("上下文过长")
        choices.append(tokens)
    if len(choices) < 2 or len(set(map(tuple, choices))) != len(choices):
        raise ValueError("候选调用为空或重复")
    return choices


def branch(choices):
    end = min(map(len, choices))
    for i in range(end):
        tokens = sorted({seq[i] for seq in choices})
        if len(tokens) > 1:
            return i, tokens
    raise ValueError("原生动作不是前缀无歧义编码")


def supervised(choices, correct):
    target = choices[correct]
    while len(choices) > 1:
        pos, allowed = branch(choices)
        yield pos, allowed, target[pos]
        choices = [x for x in choices if x[pos] == target[pos]]


def choose(tok, model, row, aliases=False):
    import torch

    visible, reverse = local_ids(row) if aliases else (row, {})
    choices = render(tok, visible)
    indices = list(range(len(choices)))
    while len(indices) > 1:
        pos, allowed = branch([choices[i] for i in indices])
        ids = torch.tensor([choices[indices[0]][:pos]])
        logits = model(input_ids=ids, logits_to_keep=1, use_cache=False).logits[0, -1, allowed]
        token = allowed[int(logits.argmax())]
        indices = [i for i in indices if choices[i][pos] == token]
    # 解析完整的原生调用，包括候选中固定的参数字符，不执行自由文本。
    prefix = tok.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=True)
    full = tok.decode(choices[indices[0]])
    if not full.startswith(prefix) or not full.endswith(tok.eos_token):
        raise ValueError("模板不匹配")
    result = calls(full[len(prefix) : -len(tok.eos_token)])
    if aliases:
        result = resolve(result, reverse)
    if result != row["options"][indices[0]]:
        raise ValueError("函数渲染不一致")
    return result


def read(folder):
    m = json.loads((folder / "manifest.json").read_text("utf8"))
    rows = [json.loads(s) for s in (folder / "actions.jsonl").read_text("utf8").splitlines()]
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if m["source"] != "rules_replayed" or hashlib.sha256(raw).hexdigest() != m["hash"] or not rows:
        raise ValueError("训练清单不匹配")
    if any(int(x["uid"].split("-")[2]) >= 14 or x["target"] not in x["options"] for x in rows):
        raise ValueError("非训练集样本或目标不可达")
    records = [json.loads(s) for s in (folder / "episodes.jsonl").read_text("utf8").splitlines()]
    raw = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(raw).hexdigest() != m["records"] or any(
        r["split"] != "train" or r["dataset"] != m["dataset"] or not r["score"]["passed"]
        for r in records
    ):
        raise ValueError("原始记录校验失败")
    by_task = {r["task_id"]: r for r in records}
    for row in rows:
        step = by_task[row["uid"]]["steps"][row["turn"] - 1]
        target = [
            dict(name=a["name"], arguments=json.loads(a["arguments"])) for a in step["action"]
        ]
        if target != row["target"] or any(
            not json.loads(msg["content"])["ok"] for msg in step["messages"][1:]
        ):
            raise ValueError("监督动作未成功执行")
    return rows


def cache(model, tok, rows, aliases=False, budget=None):
    """最后一个 MLP 输出投影之前的计算全部冻结，缓存其输入和未加低秩增量的残差。"""
    budget = budget or Budget()
    import torch

    layer = model.model.layers[-1].mlp.down_proj
    saved = {}

    def hook_x(module, args):
        saved["x"] = args[0].detach()

    def hook_h(module, args):
        saved["h"] = args[0].detach()

    hooks = [
        layer.register_forward_pre_hook(hook_x),
        model.model.norm.register_forward_pre_hook(hook_h),
    ]
    samples = []
    try:
        with torch.no_grad():
            for j, r in enumerate(rows):
                choices = render(tok, local_ids(r)[0] if aliases else r)
                correct = r["options"].index(r["target"])
                plan = list(supervised(choices, correct))
                stop = plan[-1][0]
                with budget.work():
                    model.model(
                        input_ids=torch.tensor([choices[correct][:stop]], device=budget.device),
                        use_cache=False,
                    )
                for pos, allowed, y in plan:
                    samples.append(
                        (
                            saved["x"][0, pos - 1].float().clone(),
                            saved["h"][0, pos - 1].float().clone(),
                            allowed,
                            y,
                        )
                    )
                if (j + 1) % 50 == 0:
                    print("cached", j + 1, flush=True)
    finally:
        for h in hooks:
            h.remove()
    return samples


def fit(model, tok, data, out, aliases=False, budget=None):
    budget = budget or Budget()
    import torch
    from peft import LoraConfig, get_peft_model
    from torch.nn.functional import cross_entropy

    rows = read(data)
    samples = cache(model, tok, rows, aliases, budget)
    policy = get_peft_model(
        model,
        LoraConfig(
            r=16,
            lora_alpha=32,
            lora_dropout=0,
            task_type="CAUSAL_LM",
            target_modules=["down_proj"],
            layers_to_transform=[23],
        ),
    )
    layer = model.model.layers[-1].mlp.down_proj
    a, b = layer.lora_A.default, layer.lora_B.default
    params = [p for p in policy.parameters() if p.requires_grad]
    if len(params) != 2 or layer.scaling["default"] != 2:
        raise ValueError("可训练层错误")
    x, h, options, targets = zip(*samples, strict=True)
    x = torch.stack(x)
    h = torch.stack(h)
    vocab = sorted(set().union(*map(set, options)))
    projection = model.lm_head.weight.detach()[vocab].float()
    mask = torch.tensor(
        [[k not in allowed for k in vocab] for allowed in options], device=budget.device
    )
    labels = torch.tensor([vocab.index(y) for y in targets], device=budget.device)
    norm = model.model.norm

    def logits(idx):
        # 在 FP32 中计算低秩分支和交叉熵；正式解码复载 BF16 底座及适配器。
        state = h[idx] + 2 * b(a(x[idx]))
        state = state * torch.rsqrt(state.square().mean(-1, keepdim=True) + norm.variance_epsilon)
        return ((state * norm.weight.float()) @ projection.T).masked_fill(mask[idx], -torch.inf)

    opt = torch.optim.AdamW(params, lr=0.001, weight_decay=0.01)
    style = json.loads((data / "manifest.json").read_text("utf8")).get("style", "raw")
    history = []
    for epoch in range(31):
        with budget.work():
            if style == "receipt" and epoch in (21, 26):
                opt.param_groups[0]["lr"] *= 0.2
            if epoch:
                for idx in torch.randperm(len(samples)).split(32):
                    opt.zero_grad(set_to_none=True)
                    loss = cross_entropy(logits(idx), labels[idx])
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(params, 1, error_if_nonfinite=True)
                    opt.step()
            with torch.no_grad():
                scores = logits(slice(None))
                history.append(
                    dict(
                        epoch=epoch,
                        loss=float(cross_entropy(scores, labels)),
                        correct=int((scores.argmax(-1) == labels).sum()),
                    )
                )
    if not b.weight.detach().abs().max():
        raise ValueError("无更新")
    policy.save_pretrained(out / "adapter", safe_serialization=True, save_embedding_layers=False)
    meta = dict(
        aliases=aliases,
        device=budget.device,
        style=style,
        lr_decay_epochs=[21, 26] if style == "receipt" else [],
        model=MODEL,
        revision=REV,
        seed=621,
        source="rules_replayed",
        rows=len(rows),
        branches=len(samples),
        params=sum(p.numel() for p in params),
        epochs=30,
        history=history,
        manifest=digest(data / "manifest.json"),
        adapter=digest(out / "adapter/adapter_model.safetensors"),
    )
    (out / "metrics.json").write_text(json.dumps(meta, indent=2, allow_nan=False), "utf8")
    print(history[0], history[-1], flush=True)


def main():
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path)
    p.add_argument("--run", type=Path)
    p.add_argument("--base", action="store_true")
    p.add_argument("--aliases", action="store_true", help="对文档编号使用本轮一一对应的短别名")
    args = p.parse_args()
    if sum(bool(x) for x in (args.data, args.base, args.run)) != 1:
        p.error("选择训练、复载或原始底座之一")
    os.environ["HF_HUB_OFFLINE"] = "1"
    torch.set_num_threads(2 if selected() else 5)
    torch.manual_seed(621)
    base = Path(".labmate/students") / REV
    verify(base)
    tok = AutoTokenizer.from_pretrained(base, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(
        base,
        dtype=torch.bfloat16,
        local_files_only=True,
        use_safetensors=True,
        attn_implementation="sdpa",
    ).eval()
    if args.data:
        out = Path(".labmate/branch") / uuid4().hex
        out.mkdir(parents=True)
        print(out, flush=True)
        budget = Budget()
        model.to(budget.device)
        fit(model, tok, args.data, out, args.aliases, budget)
        budget.report()
        return
    if args.run:
        report = json.loads((args.run / "metrics.json").read_text("utf8"))
        args.aliases = report.get("aliases", False)
        if report["revision"] != REV or report["adapter"] != digest(
            args.run / "adapter/adapter_model.safetensors"
        ):
            raise ValueError("适配器与训练记录不一致")
        model = PeftModel.from_pretrained(model, args.run / "adapter", local_files_only=True).eval()
    with torch.inference_mode():
        for line in sys.stdin:
            batch = json.loads(line)
            if any(set(r) != {"messages", "options"} for r in batch):
                raise ValueError("非可见输入")
            print(
                json.dumps([choose(tok, model, r, args.aliases) for r in batch], allow_nan=False),
                flush=True,
            )


if __name__ == "__main__":
    main()
