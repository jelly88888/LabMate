"""按固定版本分段下载公开模型。每个分片通过本地清单校验后才发布。"""

import argparse
import hashlib
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import IncompleteRead
from pathlib import Path
from urllib.request import Request, urlopen

from .data import HASHES, MODEL, REV
from .run import verify_weights

ROOT = f"https://huggingface.co/{MODEL}/resolve/{REV}/"
INDEX = "model.safetensors.index.json"
PARTS = json.loads(Path(__file__).with_name("weights.json").read_text("utf8"))
FILES = {
    **HASHES,
    INDEX: "77042094076611b69791a610065f28b7013b8c621795fa86ddccc8bac7d1b9df",
    **PARTS,
}
BLOCK = 32 * 1024**2


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sources():
    with urlopen(
        f"https://huggingface.co/api/models/{MODEL}/revision/{REV}?blobs=true", timeout=40
    ) as resp:
        data = json.loads(resp.read(2_000_000))
    rows = {r["rfilename"]: r for r in data["siblings"]}
    if (
        data["sha"] != REV
        or data["id"] != MODEL
        or any(rows[k]["lfs"]["sha256"] != v for k, v in PARTS.items())
    ):
        raise ValueError("远程快照与本地分片清单不一致")
    return {k: rows[k]["size"] for k in FILES}


def fetch(name, start, end, size):
    if name not in FILES or not 0 <= start < end <= size:
        raise ValueError("范围或文件名错误")
    partial = (start, end) != (0, size)
    headers = {"Range": f"bytes={start}-{end - 1}"} if partial else {}
    with urlopen(Request(ROOT + name, headers=headers), timeout=100) as r:
        if not r.geturl().startswith("https://"):
            raise ValueError("必须使用 HTTPS")
        if partial and (
            r.status != 206 or r.headers.get("Content-Range") != f"bytes {start}-{end - 1}/{size}"
        ):
            raise ValueError("响应范围不符")
        data = r.read(end - start + 1)
    if len(data) != end - start:
        raise ValueError("响应长度不符")
    return data


def download(root, workers):
    root.mkdir(parents=True, exist_ok=True)
    sizes = sources()
    print("snapshot", REV, sum(sizes.values()), flush=True)
    if set(sizes) != set(FILES):
        raise ValueError("模型清单不完整")
    remaining = 0
    for name, size in sizes.items():
        target, part = root / name, root / (name + ".partial")
        if target.is_symlink() or part.is_symlink():
            raise ValueError("快照不接受符号链接")
        if not target.exists():
            remaining += max(0, size - (part.stat().st_size if part.exists() else 0))
    if shutil.disk_usage(root).free < remaining + 1024**3:
        raise RuntimeError("空间不足")
    with ThreadPoolExecutor(workers) as pool:
        for name, size in sizes.items():
            path = root / name
            if path.exists():
                if sha(path) != FILES[name]:
                    raise ValueError("已有文件摘要错误 " + name)
                continue
            part = root / (name + ".partial")
            offset = part.stat().st_size if part.exists() else 0

            def get(start, name=name, size=size):
                for i in range(6):
                    try:
                        return fetch(name, start, min(start + BLOCK, size), size)
                    except (ValueError, OSError, IncompleteRead) as exc:
                        print("retry", name, start, type(exc).__name__, i, flush=True)
                        if i == 5:
                            raise RuntimeError("下载失败，可续传") from None
                        time.sleep(2**i)

            with part.open("ab") as f:
                for base in range(offset, size, BLOCK * workers):
                    for b in pool.map(get, range(base, min(size, base + BLOCK * workers), BLOCK)):
                        f.write(b)
                    f.flush()
                    print(int(time.time()), name, f.tell(), size, flush=True)
            if sha(part) != FILES[name]:
                raise ValueError("部分文件摘要错误，保留供排查 " + name)
            os.rename(part, path)
    verify_weights(root)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, default=Path(".labmate/models"))
    p.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    a = p.parse_args()
    download(a.root / REV, a.workers)
