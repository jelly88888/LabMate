"""隔离原生库加载。子进程只从标准输入读取已授权的图片，不接受文件路径。"""

import json
import os
import subprocess
import sys
import sysconfig
from contextlib import nullcontext
from pathlib import Path


def runtime_directory():
    if sys.platform == "win32":
        # uv 的 msvc-runtime 将 DLL 安装到当前解释器的 Scripts 目录。
        return os.add_dll_directory(sysconfig.get_path("scripts"))
    return nullcontext()


def run_native(mode, data=b""):
    try:
        p = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), mode],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        rows = json.loads(p.stdout)
        if not isinstance(rows, list):
            raise ValueError
        return rows
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise RuntimeError("本地 ONNX 子进程不可用") from exc


if __name__ == "__main__":
    with runtime_directory():
        if sys.argv[1] == "ocr":
            from rapidocr_onnxruntime import RapidOCR

            engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1, text_score=0.15)
            rows, _ = engine(sys.stdin.buffer.read())
            print(json.dumps((rows or [])[:201], allow_nan=False, default=float))
        elif sys.argv[1] == "probe":
            import onnxruntime

            if "CPUExecutionProvider" not in onnxruntime.get_available_providers():
                raise RuntimeError("CPU 推理不可用")
            print("[]")
