"""锁定模型来源，仅加载本地已校验的 ONNX 图，不导入远端 Python 代码。"""

import hashlib
import sys
from functools import lru_cache
from pathlib import Path
from threading import Lock

from ..materials import is_link
from ..native_worker import run_native, runtime_directory

DENSE = "bge-small-zh-v1.5"
CROSS = "bge-reranker-base"
SPECS = {
    DENSE: (
        "75c43b069aac4d136ba6bc1122f995fedcfd2781",
        {
            "model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
            "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
        },
    ),
    CROSS: (
        "280bcc27a84e0b898c251e06fddb25171bd9b101",
        {
            "model_quantized.onnx": "dd98f3e67837d23210a6b7550c08cced4f61845b940ac45be3565840a10f3244",
            "tokenizer.json": "48564c5c7d3fa64d85d95e65414a542385f88b0f128fd8d4163fd7a57f2be05c",
        },
    ),
}
_load_lock = Lock()


def model_path(root: Path, name: str):
    if name not in SPECS:
        raise ValueError("未知模型")
    path = root.resolve(strict=True)
    for child in [".labmate", "models", name]:
        path = path / child
        if path.is_symlink() or path.exists() and (not path.is_dir() or is_link(path)):
            raise ValueError("不能从链接目录加载模型")
    return path


def signature(root, name):
    directory = model_path(root, name)
    stamps = []
    for filename in SPECS[name][1]:
        path = directory / filename
        if not path.is_file() or is_link(path) or path.stat().st_nlink != 1:
            raise FileNotFoundError(name)
        stamps.append((path.stat().st_mtime_ns, path.stat().st_size))
    return directory, tuple(stamps)


@lru_cache(maxsize=4)
def _verify(directory, stamps):
    for filename, expected in SPECS[directory.name][1].items():
        with (directory / filename).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError("模型文件校验失败")
    return True


def available(root, name):
    try:
        return _verify(*signature(root, name))
    except (OSError, ValueError):
        return False


def load(root, name):
    # 防止多个启动中的任务同时构建同一个会话。
    with _load_lock:
        path, stamps = signature(root, name)
        _verify(path, stamps)
        return _session(path, stamps)


@lru_cache(maxsize=2)
def _session(path, stamps):
    return Encoder(path)


class Encoder:
    def __init__(self, directory):
        if sys.platform == "win32" and "onnxruntime" not in sys.modules:
            run_native("probe")
        with runtime_directory():
            import onnxruntime as ort
        from tokenizers import Tokenizer

        self.name = directory.name
        self.embedding_id = self.name + ":" + SPECS[self.name][0] + ":lower-cls-v1"
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.engine = ort.InferenceSession(
            str(directory / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        pad = "[PAD]" if self.name == DENSE else "<pad>"
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id(pad), pad_token=pad)

    def _infer(self, batch):
        import numpy as np

        rows = self.tokenizer.encode_batch(batch)
        feeds = {
            v.name: np.asarray(
                [
                    getattr(
                        row, {"input_ids": "ids", "token_type_ids": "type_ids"}.get(v.name, v.name)
                    )
                    for row in rows
                ],
                dtype=np.int64,
            )
            for v in self.engine.get_inputs()
        }
        return self.engine.run(None, feeds)[0]

    def embed(self, texts):
        import numpy as np

        result = []
        for i in range(0, len(texts), 8):
            hidden = self._infer([t.lower() for t in texts[i : i + 8]])[:, 0, :]
            result.extend((hidden / np.linalg.norm(hidden, axis=1, keepdims=True)).tolist())
        return result

    def embed_query(self, query):
        return self.embed(["为这个句子生成表示以用于检索相关文章：" + query])[0]

    def rerank(self, query, texts):
        return [
            float(v)
            for i in range(0, len(texts), 4)
            for v in self._infer([(query, t) for t in texts[i : i + 4]]).reshape(-1)
        ]
