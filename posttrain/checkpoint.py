"""断点仅允许来自用户自己生成的本地目录，保存可训练参数、优化器、随机状态。"""

import json
from pathlib import Path

from .data import REV, digest


def signature(args):
    return dict(
        version=1,
        revision=REV,
        mode=args.mode,
        seed=args.seed,
        data=digest(args.data / "manifest.json"),
        limit=args.limit,
        accumulation=args.accumulation,
        lr=args.lr,
        rank=8,
    )


def save(out, params, opt, config, trace):
    import torch

    folder = out / f"step-{len(trace):06d}"
    folder.mkdir()
    data = folder / "state.pt"
    torch.save(
        dict(
            params={k: v.detach().cpu() for k, v in params.items()},
            optimizer=opt.state_dict(),
            cpu_rng=torch.get_rng_state(),
            cuda_rng=torch.cuda.get_rng_state() if config["mode"] != "smoke" else None,
        ),
        data,
    )
    # 先完成张量文件，再写清单。缺清单或摘要不符的断点不能继续。
    report = dict(config=config, trace=trace, sha256=digest(data))
    (folder / "checkpoint.json").write_text(json.dumps(report, allow_nan=False), "utf8")


def metadata(path: Path, config, steps):
    report = json.loads((path / "checkpoint.json").read_text("utf8"))
    trace = report["trace"]
    if (
        report["config"] != config
        or not 0 < len(trace) < steps
        or [t["step"] for t in trace] != list(range(1, len(trace) + 1))
        or digest(path / "state.pt") != report["sha256"]
    ):
        raise ValueError("断点数据、训练配置、目标步数或文件校验失败")
    return trace


def restore(path, params, opt, config, steps):
    import torch

    trace = metadata(path, config, steps)
    state = torch.load(path / "state.pt", map_location="cpu", weights_only=True)
    if set(state["params"]) != set(params):
        raise ValueError("LoRA 层与断点不匹配")
    with torch.no_grad():
        for name, param in params.items():
            saved = state["params"][name]
            if saved.shape != param.shape or saved.dtype != param.dtype:
                raise ValueError("断点参数形状或精度发生变化")
            param.copy_(saved)
    opt.load_state_dict(state["optimizer"])
    torch.set_rng_state(state["cpu_rng"])
    if state["cuda_rng"] is not None:
        torch.cuda.set_rng_state(state["cuda_rng"])
    return trace
