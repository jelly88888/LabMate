"""服务端配置和单次授权。确认后若文件、对话、参数、服务或课程配置变化，拒绝发送。"""

import base64
import ctypes
import os
import secrets
import time
from ctypes import wintypes
from hashlib import sha256
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from pydantic import ConfigDict

from ..config import Settings
from ..journal import directory
from ..providers.diagnostics import diagnose
from .catalog import Search, library
from .memory import recall
from .schemas import Payload, Start
from .store import checked, ordinary


class Options(Settings):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Literal["openai-compatible"] = "openai-compatible"
    clear_key: bool = False


class Probe(Payload):
    authorization: str


def windows_secret(data: bytes, seal: bool):
    """DPAPI 绑定当前 Windows 用户，禁止弹出交互式密钥窗口。"""

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("ptr", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.addressof(buf))
    dst = Blob()
    crypt = ctypes.windll.crypt32
    func = crypt.CryptProtectData if seal else crypt.CryptUnprotectData
    if not func(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise OSError("DPAPI")
    try:
        return ctypes.string_at(dst.ptr, dst.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.ptr))


def settings(tasks):
    initial = Settings.load(ordinary(tasks.root / ".env"))
    row = tasks.db.get("options", "active", False)
    if not row:
        return initial
    values = dict(row["settings"])
    if row["source"] == "env" and values["base_url"] == initial.base_url:
        values["api_key"] = initial.api_key
    elif row["source"] == "windows" and os.name == "nt":
        values["api_key"] = windows_secret(base64.b64decode(row["sealed"]), False).decode()
    elif row["source"] == "memory":
        values["api_key"] = tasks.secret
    return Settings.model_validate(values)


def public(cfg):
    # .env 中误填的凭据与查询串也不能经设置页返回。
    url = urlsplit(cfg.base_url)
    values = cfg.model_dump(exclude={"api_key"})
    if url.username is not None or url.query or url.fragment:
        values["base_url"] = ""
    key = cfg.api_key.get_secret_value()
    if key:
        values = {
            k: v.replace(key, "[REDACTED]") if isinstance(v, str) else v for k, v in values.items()
        }
    return {
        **values,
        "provider": "openai-compatible",
        "has_key": bool(cfg.api_key.get_secret_value()),
        "storage": "Windows DPAPI" if os.name == "nt" else "当前进程",
    }


def fingerprint(tasks, cfg, lib, uid, body):
    scope = None
    if lib:
        scope = (
            lib.course.model_dump(),
            lib.job,
            lib.demo,
            sorted((k, v.file_hash) for k, v in lib.docs.items()),
            sorted(lib.parts),
        )
    history = None
    if uid:
        path = ordinary(directory(tasks.root, uid) / "state.json")
        history = (
            tasks.db.get("tasks", uid)["updated"],
            sha256(path.read_bytes()).digest() if path.exists() else None,
        )
    return sha256(
        repr(
            (
                cfg.model_dump(),
                cfg.api_key.get_secret_value(),
                uid,
                history,
                recall(tasks, uid, body),
                scope,
                body.model_dump(exclude={"authorization"}) if body else None,
            )
        ).encode()
    ).digest()


def issue(tasks, cfg, lib=None, uid="", body=None):
    cfg.endpoint()
    if isinstance(body, Start):
        if (
            not body.online
            or (body.vision and not cfg.vision_model)
            or (body.embeddings and not cfg.embedding_model)
        ):
            raise HTTPException(422, "请先配置所选模型")
    if isinstance(body, Search) and (body.mode == "bm25" or not cfg.embedding_model):
        raise HTTPException(422, "请先配置向量模型")
    token = secrets.token_urlsafe(32)
    now = time.monotonic()
    with tasks.lock:
        tasks.permits = {k: v for k, v in tasks.permits.items() if v[0] > now}
        tasks.permits[token] = (now + 180, fingerprint(tasks, cfg, lib, uid, body))
    return {
        "authorization": token,
        "memories": recall(tasks, uid, body),
        "settings": public(cfg),
        "files": [{"path": d.file_path, "type": d.source_type} for d in lib.docs.values()]
        if lib
        else [],
    }


def consume(tasks, cfg, token, lib=None, uid="", body=None):
    with tasks.lock:
        permit = tasks.permits.pop(token, None)
    if (
        not permit
        or permit[0] < time.monotonic()
        or permit[1] != fingerprint(tasks, cfg, lib, uid, body)
    ):
        raise HTTPException(403, "未授权或范围已改变，请重新确认")


def mount_options(app, tasks):
    @app.get("/api/settings")
    def get_settings():
        return public(tasks.settings())

    @app.patch("/api/settings")
    def save(body: Options):
        with tasks.lock:
            previous = tasks.settings()
            secret = body.api_key.get_secret_value()
            if (
                previous.base_url != body.base_url
                and previous.api_key.get_secret_value()
                and not (secret or body.clear_key)
            ):
                raise HTTPException(422, "更换地址后请重新输入密钥或清除旧密钥")
            body.model_copy(
                update={
                    "model": "check",
                    "api_key": body.api_key
                    or previous.api_key
                    or Settings(api_key="check").api_key,
                }
            ).endpoint()
            row = tasks.db.get("options", "active", False) or {"source": "env"}
            row["settings"] = body.model_dump(exclude={"api_key", "provider", "clear_key"})
            if body.clear_key or (previous.base_url != body.base_url and not secret):
                row = {"settings": row["settings"], "source": "empty"}
                tasks.secret = ""
            elif secret:
                if not secret.isascii() or not secret.isprintable() or len(secret) > 2048:
                    raise HTTPException(422, "请检查密钥格式")
                if os.name == "nt":
                    row.update(
                        source="windows",
                        sealed=base64.b64encode(windows_secret(secret.encode(), True)).decode(),
                    )
                else:
                    tasks.secret = secret
                    row.update(source="memory")
            tasks.db.put("options", "active", row)
            tasks.permits.clear()
            return get_settings()

    @app.post("/api/settings/diagnostics")
    def diagnostics():
        return diagnose()

    @app.post("/api/settings/diagnostics/authorization")
    def authorize_diagnostic():
        return issue(tasks, tasks.settings(), body=Probe(authorization=""))

    @app.post("/api/settings/diagnostics/live")
    def live_diagnostic(body: Probe):
        cfg = tasks.settings()
        consume(tasks, cfg, body.authorization, body=body)
        if not cfg.budget or not cfg.input_price or not cfg.output_price:
            raise HTTPException(422, "需先保存正预算与输入输出单价")
        return diagnose(cfg, confirmed=True)

    @app.post("/api/settings/authorization")
    def probe_consent():
        return issue(tasks, tasks.settings())

    @app.post("/api/settings/test-connection")
    def probe(body: Probe):
        cfg = tasks.settings()
        consume(tasks, cfg, body.authorization)
        try:
            response = httpx.get(
                cfg.base_url.rstrip("/") + "/models",
                headers={"Authorization": "Bearer " + cfg.api_key.get_secret_value()},
                timeout=cfg.timeout,
                follow_redirects=False,
            )
            response.raise_for_status()
            data = response.json()["data"]
            return {"listed": any(m["id"] == cfg.model for m in data)}
        except (ValueError, TypeError, KeyError, httpx.HTTPError):
            raise HTTPException(502, "模型列表不可用，请检查配置或服务是否支持 /models") from None

    @app.post("/api/tasks/{uid}/authorization")
    def authorize(uid: str, body: Start):
        row = tasks.db.get("tasks", checked(uid))
        lib = library(tasks, row["course_id"], row["job"], row["demo"], chunking=body.chunking)
        return issue(tasks, tasks.settings(), lib, uid, body)

    @app.post("/api/knowledge/authorization")
    def search_authorize(body: Search):
        return issue(
            tasks, tasks.settings(), library(tasks, body.course_id, body.job, body.demo), body=body
        )
