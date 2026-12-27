"""同一开发集逐项贪心解码，独立核对工具选择、参数和调用顺序。"""

import argparse
import json
import os
import re
from pathlib import Path

from .cold import REV, read_data, verify
from .data import digest


def calls(text):
    pattern = r"<tool_call>\s*(.*?)\s*</tool_call>"
    if re.sub(pattern, "", text, flags=re.S).strip():
        return []

    def unique(items):
        result = dict(items)
        if len(items) != len(result):
            raise ValueError("重复参数")
        return result

    def invalid_number(_):
        raise ValueError("非有限数")

    try:
        actions = [
            json.loads(x, object_pairs_hook=unique, parse_constant=invalid_number)
            for x in re.findall(pattern, text, re.S)
        ]
        if any(
            not isinstance(x, dict)
            or set(x) != {"name", "arguments"}
            or not isinstance(x["name"], str)
            or not isinstance(x["arguments"], dict)
            for x in actions
        ):
            return []
        return actions
    except (ValueError, RecursionError):
        return []


def score(row, text):
    expected = [c["function"] for c in row["messages"][-1]["tool_calls"]]
    actual = calls(text)
    names = [a["name"] for a in actual]
    return dict(
        kind=row["kind"],
        parsed=bool(actual),
        names=names,
        selected=names == [a["name"] for a in expected],
        exact=json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
    )


def decode(model, tok, inputs):
    prompts = [
        tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        for messages in inputs
    ]
    batch = tok(prompts, return_tensors="pt", padding=True, add_special_tokens=False)
    width = batch["input_ids"].size(1)
    if width > 1024:
        raise ValueError("上下文过长")
    output = model.generate(
        **batch,
        max_new_tokens=196,
        do_sample=False,
        pad_token_id=tok.pad_token_id,
        eos_token_id=tok.eos_token_id,
    )
    return [
        x.split(tok.eos_token)[0]
        for x in tok.batch_decode(output[:, width:], skip_special_tokens=False)
    ]


def main():
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument(
        "--order-audit", action="store_true", help="另存绑定训练记录和适配器的顺序对照结果"
    )
    p.add_argument(
        "--stdio", action="store_true", help="只在本地接收成批可见提示，返回结构化工具调用"
    )
    a = p.parse_args()
    torch.set_num_threads(5)
    os.environ["HF_HUB_OFFLINE"] = "1"
    metrics = json.loads((a.run / "metrics.json").read_text("utf8"))
    if metrics["manifest"] != digest(a.data / "manifest.json") or metrics["revision"] != REV:
        raise ValueError("训练来源不符")
    _, dev = read_data(a.data)
    base = Path(".labmate/students") / REV
    verify(base)
    tok = AutoTokenizer.from_pretrained(base, local_files_only=True, padding_side="left")
    model = AutoModelForCausalLM.from_pretrained(
        base,
        dtype=torch.bfloat16,
        local_files_only=True,
        use_safetensors=True,
        attn_implementation="sdpa",
    )
    report = {}
    output = a.run / "dev_eval.json"
    if a.order_audit:
        output = a.run / "order_eval.json"
        report["metrics"] = digest(a.run / "metrics.json")
        report["adapter"] = digest(
            a.run / f"adapter-{metrics['epochs']}" / "adapter_model.safetensors"
        )
    for mode in ("base", "sft"):
        if mode == "sft":
            model = PeftModel.from_pretrained(
                model, a.run / f"adapter-{metrics['epochs']}", local_files_only=True
            )
        model.eval()
        if a.stdio:
            if mode == "base":
                continue
            import sys

            with torch.inference_mode():
                for line in sys.stdin:
                    inputs = json.loads(line)
                    if not 1 <= len(inputs) <= 6:
                        raise ValueError("批大小错误")
                    print(
                        json.dumps([calls(t) for t in decode(model, tok, inputs)], allow_nan=False),
                        flush=True,
                    )
            return
        results = []
        with torch.inference_mode():
            for i in range(0, len(dev), 4):
                rows = dev[i : i + 4]
                generations = decode(model, tok, [x["messages"][:2] for x in rows])
                results.extend(
                    score(row, text) for row, text in zip(rows, generations, strict=True)
                )
                print(mode, len(results), flush=True)
        report[mode] = {k: sum(r[k] for r in results) for k in ("parsed", "selected", "exact")}
        report[mode].update(count=len(results), details=results)
        print(mode, report[mode]["selected"], report[mode]["exact"], flush=True)
        output.write_text(json.dumps(report, indent=2), "utf8")


if __name__ == "__main__":
    main()
