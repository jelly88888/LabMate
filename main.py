"""Windows 兼容入口。仅切换到本项目通过 uv 创建的 Python 环境。"""

import os
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    interpreter = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if interpreter.is_file() and Path(sys.prefix).resolve() != root / ".venv":
        raise SystemExit(subprocess.call([str(interpreter), str(root / "main.py"), *sys.argv[1:]]))
    from labmate.cli import main

    raise SystemExit(main())
