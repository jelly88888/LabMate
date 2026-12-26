"""只要页面源码、清单或构建配置较新就重新构建。"""

from pathlib import Path


def current(frontend):
    page = frontend / "dist/index.html"
    if not page.is_file() or not (frontend / "dist/assets").is_dir():
        return False
    sources = [
        *frontend.glob("*.*"),
        *(frontend / "src").rglob("*"),
        *(frontend / "public").rglob("*"),
    ]
    return all(not p.is_file() or p.stat().st_mtime_ns <= page.stat().st_mtime_ns for p in sources)


if __name__ == "__main__":
    raise SystemExit(0 if current(Path(__file__).resolve().parents[1] / "frontend") else 1)
