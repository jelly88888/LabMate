"""Windows 单实例启动。用项目自己的本地控制文件停止，绝不按端口杀进程。"""

import json
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import uvicorn

from labmate.api.app import create_app
from labmate.api.store import ordinary, read_json
from labmate.materials import is_link

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"


def ready(port):
    try:
        return (
            httpx.get(f"http://{HOST}:{port}/api/health", trust_env=False, timeout=1)
            .json()
            .get("app")
            == "LabMate"
        )
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def visit(port):
    url = f"http://{HOST}:{port}"
    print("LabMate 工作台", url, flush=True)
    if os.getenv("LABMATE_NO_BROWSER") != "1":
        webbrowser.open(url)


def main():
    import msvcrt

    base = ROOT / ".labmate"
    base.mkdir(exist_ok=True)
    if is_link(base):
        raise ValueError("缓存目录不能是链接")
    lock = ordinary(base / "service.lock").open("a+b")
    control = ordinary(base / "service.json")
    stop = ordinary(base / "stop.txt")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        for _ in range(60):
            try:
                info = read_json(control, {})
                if info and ready(info["port"]):
                    if "--stop" in sys.argv:
                        stop.write_text(info["id"], encoding="ascii")
                        print("已请求停止本项目服务，正在保存任务。")
                    else:
                        visit(info["port"])
                    return
            except ValueError:
                pass
            time.sleep(0.2)
        raise RuntimeError("当前项目已有服务正在启动或关闭，请稍后重试") from None
    if "--stop" in sys.argv:
        print("本项目没有正在运行的服务。")
        return
    with socket.socket() as sock:
        try:
            sock.bind((HOST, 8000))
        except OSError:
            sock.bind((HOST, 0))
            print("端口 8000 已占用，改用空闲端口。")
        port = sock.getsockname()[1]
        token = secrets.token_hex(16)
        control.write_text(json.dumps({"port": port, "id": token}), encoding="utf8")
        app = create_app(ROOT)
        server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, access_log=False))

        def watch():
            while not server.should_exit and not (server.started and ready(port)):
                time.sleep(0.2)
            if not server.should_exit:
                print("用 Ctrl+C 或 Stop-LabMate.bat 停止服务。")
                visit(port)
            while not server.should_exit:
                if ordinary(stop).exists() and stop.read_text("ascii") == token:
                    server.should_exit = True
                time.sleep(0.3)

        threading.Thread(target=watch, daemon=True).start()
        server.run(sockets=[sock])
        if not server.started:
            raise RuntimeError("服务启动失败")
    lock.close()


if __name__ == "__main__":
    main()
