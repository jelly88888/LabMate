"""本地受约束 GRPO。冻结 Qwen，只优化最后一层 down_proj 上的两块 LoRA 矩阵。
模型进程只接收可见候选和组末奖励。单一后继的 token 概率为 1，不参与损失。
"""

import argparse
import json
import math
import os
import sys
from collections import OrderedDict
from pathlib import Path

from .branch import branch, render
from .cold import MODEL, REV, verify
from .data import digest
from .shared import Budget, selected


def advantages(scores):
    if not 2 <= len(scores) <= 16 or any(not math.isfinite(x) or not 0 <= x <= 1 for x in scores):
        raise ValueError("组奖励非法")
    mean = sum(scores) / len(scores)
    std = math.sqrt(sum((x - mean) ** 2 for x in scores) / len(scores))
    return [(x - mean) / std if std > 1e-8 else 0.0 for x in scores]


def objective(logits, old, ref, idx, adv, clip, beta):
    """只对真实分支的条件分布计算精确 KL，分母为采样时的旧策略。"""
    import torch

    logp = logits.log_softmax(0)
    ratio = (logp[idx] - old).exp()
    kl = (logp.exp() * (logp - ref)).sum()
    gain = torch.minimum(ratio * adv, ratio.clamp(1 - clip, 1 + clip) * adv)
    return -gain + beta * kl, kl, ratio


class Policy:
    def __init__(self, run, seed, temperature, lr):
        import torch
        from safetensors.torch import load_file
        from transformers import AutoModelForCausalLM, AutoTokenizer

        os.environ["HF_HUB_OFFLINE"] = "1"
        torch.set_num_threads(2 if selected() else 5)
        torch.manual_seed(seed)
        meta = json.loads((run / "metrics.json").read_text("utf8"))
        path = run / "adapter/adapter_model.safetensors"
        if (
            meta["model"] != MODEL
            or meta["revision"] != REV
            or meta["adapter"] != digest(path)
            or meta.get("aliases")
            or meta["style"] != "receipt"
            or meta["source"] != "rules_replayed"
        ):
            raise ValueError("需要 V0.6.2 的原始编号 receipt SFT")
        base = Path(".labmate/students") / REV
        verify(base)
        self.tok = AutoTokenizer.from_pretrained(base, local_files_only=True)
        self.model = (
            AutoModelForCausalLM.from_pretrained(
                base,
                dtype=torch.bfloat16,
                local_files_only=True,
                use_safetensors=True,
                attn_implementation="sdpa",
            )
            .eval()
            .requires_grad_(False)
        )
        tensors = load_file(path)
        self.names = [
            f"base_model.model.model.layers.23.mlp.down_proj.lora_{i}.weight" for i in "AB"
        ]
        if sorted(tensors) != self.names:
            raise ValueError("非最后一层低秩适配器")
        cfg = json.loads((run / "adapter/adapter_config.json").read_text("utf8"))
        if (cfg["r"], cfg["lora_alpha"], cfg["lora_dropout"]) != (16, 32, 0):
            raise ValueError("低秩配置错误")
        self.budget = Budget()
        self.model.to(self.budget.device)
        self.ref = [tensors[n].float().to(self.budget.device) for n in self.names]
        self.params = [torch.nn.Parameter(t.clone()) for t in self.ref]
        self.opt = torch.optim.AdamW(self.params, lr=lr, weight_decay=0)
        self.temperature = temperature
        self.cache = OrderedDict()
        self.samples = []
        self.model.model.layers[-1].mlp.down_proj.register_forward_pre_hook(self.capture)

    def capture(self, module, args):
        self.x = args[0][0, -1].float().clone()

    def features(self, ids):
        import torch

        key = tuple(ids)
        if key not in self.cache:
            # norm 前的残差由末层输出直接取得，不反传进冻结的 Transformer。
            saved = []
            hook = self.model.model.norm.register_forward_pre_hook(
                lambda m, a: saved.append(a[0][0, -1].float().clone())
            )
            try:
                self.model.model(
                    input_ids=torch.tensor([ids], device=self.budget.device), use_cache=False
                )
            finally:
                hook.remove()
            self.cache[key] = (self.x, saved[0])
            if len(self.cache) > 1536:
                self.cache.popitem(last=False)
        self.cache.move_to_end(key)
        return self.cache[key]

    def predict(self, state, params):
        import torch

        x, h, proj = state
        a, b = params
        v = h + 2 * (b @ (a @ x))
        norm = self.model.model.norm
        v = v * torch.rsqrt(v.square().mean() + norm.variance_epsilon)
        return (proj @ (v * norm.weight.float())) / self.temperature

    def act(self, row, greedy):
        import torch

        if set(row) != {"messages", "options"}:
            raise ValueError("非可见字段")
        with torch.no_grad():
            choices = render(self.tok, row)
            remaining = list(range(len(choices)))
            trace = []
            while len(remaining) > 1:
                pos, allowed = branch([choices[i] for i in remaining])
                state = (
                    *self.features(choices[remaining[0]][:pos]),
                    self.model.lm_head.weight[allowed].float(),
                )
                logp = self.predict(state, self.params).log_softmax(0)
                ref = self.predict(state, self.ref).log_softmax(0)
                idx = int(logp.argmax() if greedy else torch.multinomial(logp.exp(), 1))
                if not greedy:
                    self.samples[-1].append((state, logp[idx], ref, idx))
                token = allowed[idx]
                trace.append(
                    dict(
                        position=pos,
                        token=token,
                        allowed=allowed,
                        old=float(logp[idx]),
                        reference=float(ref[idx]),
                    )
                )
                remaining = [i for i in remaining if choices[i][pos] == token]
            return dict(choice=remaining[0], branches=trace)

    def update(self, rewards, epochs=2):
        import torch

        adv = advantages(rewards)
        if len(self.samples) != len(adv) or not all(self.samples):
            raise ValueError("组样本不足")
        info = dict(
            advantages=adv,
            updates=0,
            loss=0.0,
            kl=0.0,
            delta=0.0,
            tokens=sum(map(len, self.samples)),
        )
        if any(adv):
            start = [p.detach().clone() for p in self.params]
            for epoch in range(epochs):
                self.opt.zero_grad(set_to_none=True)
                losses = []
                kls = []
                for trajectory, a in zip(self.samples, adv, strict=True):
                    values = []
                    for state, old, ref, idx in trajectory:
                        loss, kl, ratio = objective(
                            self.predict(state, self.params), old, ref, idx, a, 0.2, 0.02
                        )
                        if epoch == 0 and abs(ratio.item() - 1) > 1e-5:
                            raise ValueError("旧策略概率不一致")
                        values.append(loss)
                        kls.append(kl.detach())
                    losses.append(torch.stack(values).mean())
                loss = torch.stack(losses).mean()
                loss.backward()
                grad = torch.nn.utils.clip_grad_norm_(self.params, 1.0, error_if_nonfinite=True)
                self.opt.step()
                info.update(
                    updates=epoch + 1,
                    loss=loss.item(),
                    kl=max(0.0, torch.stack(kls).mean().item()),
                    grad=grad.item(),
                )
            info["delta"] = max(
                (a - b.detach()).abs().max().item() for a, b in zip(start, self.params, strict=True)
            )
        self.samples.clear()
        return info

    def checkpoint(self, folder, restore=False):
        import torch
        from safetensors.torch import load_file, save_file

        path = folder / "adapter_model.safetensors"
        state = folder / "state.pt"
        if restore:
            tensors = load_file(path)
            with torch.no_grad():
                for name, p in zip(self.names, self.params, strict=True):
                    p.copy_(tensors[name])
            saved = torch.load(state, weights_only=True, map_location="cpu")
            self.opt.load_state_dict(saved["optimizer"])
            torch.set_rng_state(saved["rng"])
            if self.budget.uuid:
                torch.cuda.set_rng_state(saved["cuda_rng"])
        else:
            folder.mkdir(parents=True, exist_ok=False)
            save_file(dict(zip(self.names, [p.detach() for p in self.params], strict=True)), path)
            payload = dict(optimizer=self.opt.state_dict(), rng=torch.get_rng_state())
            if self.budget.uuid:
                payload["cuda_rng"] = torch.cuda.get_rng_state()
            torch.save(payload, state)
        return [digest(path), digest(state)]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--temperature", type=float, required=True)
    p.add_argument("--lr", type=float, required=True)
    args = p.parse_args()
    model = Policy(args.run, args.seed, args.temperature, args.lr)
    for line in sys.stdin:
        cmd = json.loads(line)
        op = cmd["op"]
        if op == "start":
            model.samples.append([])
            result = True
        elif op == "act":
            with model.budget.work():
                result = model.act(cmd["row"], cmd["greedy"])
        elif op == "update":
            with model.budget.work():
                result = model.update(cmd["rewards"])
        elif op in ("save", "restore"):
            result = model.checkpoint(args.out / f"group-{int(cmd['group'])}", op == "restore")
        else:
            raise ValueError("未知操作")
        print(json.dumps(result, allow_nan=False), flush=True)

    model.budget.report()


if __name__ == "__main__":
    main()
