"""在独立 CPU torch 环境核对裁剪、梯度方向和 KL，无需下载模型。"""

import torch

from .grpo import objective


def main():
    x = torch.tensor([0.0, 0.0], requires_grad=True)
    ref = x.detach().log_softmax(0)
    for adv in (1.0, -1.0):
        loss, kl, ratio = objective(x, ref[0], ref, 0, adv, 0.2, 0.02)
        assert ratio.item() == 1 and kl.item() == 0
        gradient = torch.autograd.grad(loss, x)[0]
        torch.testing.assert_close(gradient, torch.tensor([-0.5 * adv, 0.5 * adv]))
    for adv, offset in ((1.0, 3.0), (-1.0, -3.0)):
        z = torch.tensor([offset, 0.0], requires_grad=True)
        loss, kl, _ = objective(z, ref[0], ref, 0, adv, 0.2, 0)
        assert kl > 0 and torch.autograd.grad(loss, z)[0].abs().sum().item() == 0
    z = torch.tensor([0.2, -0.2], dtype=torch.float64, requires_grad=True)
    base = z.detach().log_softmax(0)
    assert torch.autograd.gradcheck(lambda v: objective(v, base[0], base, 0, 1.0, 0.2, 0.02)[0], z)
    print("GRPO 梯度、正负优势裁剪和 KL 核验通过")


if __name__ == "__main__":
    main()
