"""27B 原始模型离线推理。模型进程只处理可见对话，不读取评测答案。"""

import argparse
import json
import os
import re
import sys
from copy import deepcopy
from pathlib import Path
from time import monotonic

from .data import MODEL, REV, digest, tokenizer
from .run import inspect_architecture, verify_weights
from .shared import Budget, Busy, selected
from .snapshot import FILES, INDEX, PARTS

MAX_INPUT = 12288
MAX_NEW = 384


class ProtocolError(ValueError):
    """将无效的生成标记为失败，不把原始思考或非结构化文本写入轨迹。"""


def parse(text, tools):
    """仅接受完整原生工具块。按 schema 区分数字字符串与数值，参数仍由注册表校验。"""
    specs = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
    calls = []
    text = text.strip()
    if not text or len(text) > 32768:
        raise ProtocolError("无有效调用")
    while text:
        start = re.match(r"<tool_call>\s*<function=([A-Za-z_]\w*)>\s*", text)
        if not start or start[1] not in specs or len(calls) >= 32:
            raise ProtocolError("无效工具块")
        name = start[1]
        text = text[start.end() :]
        props = specs[name].get("properties", {})
        args = {}
        while text.startswith("<parameter="):
            param = re.match(r"<parameter=([A-Za-z_]\w*)>(.*?)</parameter>\s*", text, re.S)
            if not param or param[1] in args or param[1] not in props:
                raise ProtocolError("参数结构错误")
            key, raw = param[1], param[2].strip()
            if re.search(r"</?(?:tool_call|function|parameter|think)\b", raw):
                raise ProtocolError("参数包含嵌套控制标签")
            spec = props[key]
            types = {s.get("type") for s in spec.get("anyOf", [spec])}
            if "string" in types:
                val = raw
            else:
                try:
                    val = json.loads(raw)
                    json.dumps(val, allow_nan=False)
                except (ValueError, RecursionError) as exc:
                    raise ProtocolError("参数值无效") from exc
            args[key] = val
            text = text[param.end() :]
        stop = re.match(r"</function>\s*</tool_call>\s*", text)
        if not stop:
            raise ProtocolError("工具块未闭合")
        calls.append(dict(name=name, arguments=args))
        text = text[stop.end() :]
    return calls


def render(tok, obs):
    if set(obs) != {"messages", "tools"}:
        raise ValueError("只允许可见输入")
    messages = deepcopy(obs["messages"])
    for msg in messages:
        for call in msg.get("tool_calls", []):
            fn = call["function"]
            if isinstance(fn["arguments"], str):
                fn["arguments"] = json.loads(fn["arguments"])
    prompt = tok.apply_chat_template(
        messages,
        tools=obs["tools"],
        tokenize=False,
        enable_thinking=False,
        add_generation_prompt=True,
    )
    return tok.encode(prompt, add_special_tokens=False)


def preflight(folder, complete=False):
    if folder.name != REV or digest(folder / INDEX) != FILES[INDEX]:
        raise ValueError("快照版本或索引错误")
    tok = tokenizer(folder)
    if set(json.loads((folder / INDEX).read_text("utf8"))["weight_map"].values()) != set(PARTS):
        raise ValueError("分片索引错误")
    if complete:
        missing = [name for name in PARTS if not (folder / name).is_file()]
        if missing:
            raise FileNotFoundError(f"缺少 {len(missing)} 个分片，未启动推理")
        verify_weights(folder)
    return tok


def host_budget():
    available = int(
        next(
            x.split()[1]
            for x in Path("/proc/meminfo").read_text().splitlines()
            if x.startswith("MemAvailable:")
        )
    )
    if available < 128 * 1024**2 or os.getloadavg()[0] > max(4, len(os.sched_getaffinity(0)) // 2):
        raise Busy("主机内存余量或 CPU 负载不足以安全运行")


def probe():
    """用固定数值核验 NF4 量化和 BF16 乘法，不创建或训练替代模型。"""
    if not selected():
        raise Busy("缺少设备选择")
    import torch

    budget = Budget()
    # bitsandbytes 导入时可能初始化 CUDA，必须在限额生效后导入。
    import bitsandbytes as bnb

    with budget.work(), torch.no_grad():
        w = torch.linspace(-1, 1, 256 * 256, device=budget.device, dtype=torch.bfloat16).reshape(
            256, 256
        )
        x = torch.ones(1, 256, device=budget.device, dtype=w.dtype)
        q, s = bnb.functional.quantize_4bit(w, quant_type="nf4", compress_statistics=True)
        y = bnb.matmul_4bit(x, q.t(), quant_state=s)
        error = float((y - x @ w.T).norm() / (x @ w.T).norm())
        if not 0 <= error < 0.15:
            raise ValueError("量化内核数值异常")
    budget.report()
    return dict(
        probe="nf4_bf16",
        relative_error=error,
        torch=torch.__version__,
        bitsandbytes=bnb.__version__,
    )


def load(folder, mode):
    import torch
    from transformers import AutoModelForImageTextToText, BitsAndBytesConfig

    if not selected() or mode not in {"shared", "nf4"}:
        raise Busy("需要显式选择设备与精度")
    host_budget()
    torch.set_num_threads(4)
    tok = preflight(folder, True)
    opts = dict(
        local_files_only=True,
        trust_remote_code=False,
        use_safetensors=True,
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
    )
    if mode == "nf4":
        budget = Budget(full_card=True)
        opts["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True,
        )
        opts["device_map"] = {"": 0}
        model = AutoModelForImageTextToText.from_pretrained(folder, **opts).eval()
        budget.check()
    else:
        # 常驻进程存在时仅将输出投影置于 GPU。主干分层转换，避免同时保留两份完整浮点权重。
        from torch.ao.quantization import quantize_dynamic

        # 先在 CPU 准备主干，检查资源后才允许在共享卡上分配输出层。
        model = (
            AutoModelForImageTextToText.from_pretrained(folder, **opts).eval().requires_grad_(False)
        )
        body = model.model.language_model
        for layer in body.layers:
            host_budget()
            quantize_dynamic(layer.float(), {torch.nn.Linear}, dtype=torch.qint8, inplace=True)
        if not any(isinstance(m, torch.ao.nn.quantized.dynamic.Linear) for m in body.modules()):
            raise RuntimeError("CPU 量化未生效")
        body.embed_tokens.float()
        body.norm.float()
        budget = Budget()
        with budget.work():
            model.lm_head.to(budget.device)

        def project(module, args):
            budget.check()
            if args[0].shape[-2] != 1:
                raise RuntimeError("共享卡只允许投影最后一个位置")
            return (args[0].to(device=budget.device, dtype=torch.bfloat16),)

        model.lm_head.register_forward_pre_hook(project)
        model.lm_head.register_forward_hook(lambda m, a, v: v.float().cpu())
    return tok, model, budget


def generate(obs, tok, model, budget):
    import torch
    from transformers import StoppingCriteria, StoppingCriteriaList

    tokens = render(tok, obs)
    if len(tokens) > MAX_INPUT:
        return {"error": "context_limit", "input": len(tokens), "output": 0}
    host_budget()
    budget.check()
    start = monotonic()

    class Yield(StoppingCriteria):
        def __call__(self, input_ids, scores, **kwargs):
            import time

            torch.cuda.synchronize()
            now = monotonic()
            if budget.cap > 3072:
                time.sleep(4 * (now - getattr(self, "last", start)))
            else:
                time.sleep(0.025)
            budget.check()
            host_budget()
            self.last = monotonic()
            return self.last - start > 1200

    with torch.inference_mode():
        ids = torch.tensor([tokens], device=model.get_input_embeddings().weight.device)
        ends = [tok.eos_token_id, tok.pad_token_id]
        out = model.generate(
            input_ids=ids,
            attention_mask=torch.ones_like(ids),
            max_new_tokens=MAX_NEW,
            eos_token_id=ends,
            pad_token_id=tok.pad_token_id,
            do_sample=False,
            use_cache=True,
            logits_to_keep=1,
            stopping_criteria=StoppingCriteriaList([Yield()]),
        )[0, len(tokens) :].tolist()
    result = dict(input=len(tokens), output=len(out), seconds=monotonic() - start)
    if not out or out[-1] not in ends:
        return dict(result, error="generation_limit")
    try:
        return dict(
            result, calls=parse(tok.decode(out[:-1], skip_special_tokens=False), obs["tools"])
        )
    except ProtocolError:
        return dict(result, error="invalid_tool_call")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["audit", "probe", "shared", "nf4"])
    p.add_argument("--base", type=Path, default=Path(".labmate/students") / REV)
    a = p.parse_args()
    if a.mode == "audit":
        tok = preflight(a.base)
        count = sum((a.base / f).is_file() for f in PARTS)
        if count == len(PARTS):
            verify_weights(a.base)
        print(
            json.dumps(
                dict(
                    model=MODEL,
                    revision=REV,
                    parts_present=count,
                    verified=count == len(PARTS),
                    eos=tok.eos_token_id,
                    **inspect_architecture(a.base),
                )
            )
        )
        return
    if a.mode == "probe":
        print(json.dumps(probe()))
        return
    tok, model, budget = load(a.base, a.mode)
    print(json.dumps(dict(ready=True, model=MODEL, revision=REV, mode=a.mode)), flush=True)
    try:
        for line in sys.stdin:
            result = generate(json.loads(line), tok, model, budget)
            print(json.dumps(result, allow_nan=False), flush=True)
    finally:
        budget.report()


if __name__ == "__main__":
    main()
