"""在主项目 uv 环境下生成可复现的 CPU 训练样本，完全不请求教师。"""

from pathlib import Path
from uuid import uuid4

from labmate.training.distill import build
from labmate.training.runner import rollout

if __name__ == "__main__":
    dest = Path(".labmate/distill") / uuid4().hex
    rows = [
        rollout(uid)
        for uid in ("dsp-fft-normal", "ds-dfs-normal", "mcu-led-still", "dsp13-corrected")
    ]
    report = build(rows, dest)
    if report["tiers"] != {"offline": 4}:
        raise RuntimeError("离线样本回归异常")
    print(dest)
