"""从项目根目录运行本地离线评测。"""

from pathlib import Path

from labmate.benchmark import benchmark

if __name__ == "__main__":
    raise SystemExit(benchmark(Path(__file__).resolve().parents[2]))
