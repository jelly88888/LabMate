"""仅在独立训练环境执行的数值与模板回归。"""

import argparse
from pathlib import Path

from .data import encode, read, tokenizer
from .run import loss, tiny


def main():
    import torch

    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--tokenizer", type=Path, default=Path(".labmate/qwen-tokenizer"))
    args = p.parse_args()
    tok = tokenizer(args.tokenizer)
    rows = read(args.data, "offline")
    calls = 0
    for r in rows:
        x = encode(tok, r, 12288)
        supervised = tok.decode([i for i in x["labels"] if i != -100])
        expected = sum(
            len(m["tool_calls"])
            for m, bit in zip(r["messages"], r["loss_mask"], strict=True)
            if bit
        )
        if (
            supervised.count("<tool_call>") != expected
            or "<think>" in supervised
            or "<tool_response>" in supervised
        ):
            raise ValueError("动作监督边界失败")
        calls += expected
    net = tiny(32, 256, 601).eval()
    row = dict(input_ids=[2, 5, 12, 1, 4, 9, 6], labels=[-100, -100, 12, 1, -100, 9, -100])
    with torch.no_grad():
        dense = net(
            input_ids=torch.tensor([row["input_ids"]]),
            labels=torch.tensor([row["labels"]]),
            use_cache=False,
        ).loss
        sparse = loss(net, row)
    torch.testing.assert_close(dense, sparse, atol=1e-6, rtol=1e-6)
    print("动作数", calls, "完整与稀疏投影损失", dense.item(), sparse.item())


if __name__ == "__main__":
    main()
