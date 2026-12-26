"""主动下载指定开源模型，默认只检查本地状态。"""

import argparse
import hashlib
import ssl
from pathlib import Path
from uuid import uuid4

import httpx

from labmate.rag.models import CROSS, DENSE, SPECS, available, model_path


def install(root, name):
    folder = model_path(root, name)
    folder.mkdir(exist_ok=True, parents=True)
    revision, files = SPECS[name]
    for filename, expected in files.items():
        target = folder / filename
        if target.is_symlink() or target.exists():
            if target.is_file() and not target.is_symlink() and target.stat().st_nlink == 1:
                with target.open("rb") as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() == expected:
                        continue
            raise ValueError("目标已存在但不匹配，请手工核对 " + filename)
        resource = "onnx/" + filename if filename.endswith(".onnx") else filename
        url = f"https://huggingface.co/Xenova/{name}/resolve/{revision}/{resource}"
        temp = folder / (uuid4().hex + ".part")
        with httpx.stream(
            "GET", url, verify=ssl.create_default_context(), timeout=120, follow_redirects=True
        ) as response:
            if response.status_code != 200:
                raise RuntimeError(f"下载失败 HTTP {response.status_code}")
            sha = hashlib.sha256()
            with temp.open("xb") as file:
                for data in response.iter_bytes(1024**2):
                    sha.update(data)
                    file.write(data)
                    if file.tell() > 310 * 1024**2:
                        raise ValueError("文件超过预计大小")
        if sha.hexdigest() != expected:
            raise ValueError("下载文件校验失败")
        temp.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--install", choices=["dense", "all"])
    args = parser.parse_args()
    for name in (DENSE, CROSS):
        root = Path(__file__).resolve().parents[1]
        if args.install == "all" or (args.install == "dense" and name == DENSE):
            install(root, name)
        print(name, "已验证" if available(root, name) else "未就绪")
