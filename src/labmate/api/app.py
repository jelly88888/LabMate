"""同源 FastAPI，绑定由启动器限制为 IPv4 回环地址。"""

import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..course import courses
from .bench import mount_bench
from .catalog import mount_catalog
from .evaluations import mount_evaluations
from .events import mount_events
from .media import mount_media
from .memory import mount_memory
from .options import mount_options
from .rag import mount_rag
from .reports import mount_reports
from .schemas import Archive, NewTask, Start
from .store import checked
from .tasks import Tasks
from .word import mount_word


def create_app(root: Path | None = None):
    tasks = Tasks(root or Path.cwd())

    @asynccontextmanager
    async def lifespan(_):
        yield
        tasks.close()

    app = FastAPI(
        title="LabMate", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.state.tasks = tasks

    @app.middleware("http")
    async def local(request: Request, call_next):
        h = request.headers
        host = h.get("host", "")
        if (
            not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::\d{1,5})?", host)
            or (h.get("origin") and h["origin"] != f"http://{host}")
            or h.get("sec-fetch-site") == "cross-site"
        ):
            return JSONResponse({"error": "仅允许本机同源请求"}, 403)
        if request.method not in {"GET", "HEAD"} and h.get("x-labmate") != "workspace":
            return JSONResponse({"error": "缺少工作台请求标识"}, 403)
        if (
            request.url.path == "/api/materials/upload"
            and not h.get("content-length", "").isdigit()
        ):
            return JSONResponse({"error": "需要文件大小"}, 411)
        if int(h.get("content-length", "0")) > 68 * 1024**2:
            return JSONResponse({"error": "请求超过大小限制"}, 413)
        response = await call_next(request)
        response.headers.update(
            {
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'self'; font-src 'self' data:; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
            }
        )
        return response

    @app.exception_handler(HTTPException)
    async def user_error(_, exc):
        return JSONResponse({"error": exc.detail}, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def invalid(_, exc):
        return JSONResponse(
            {
                "error": "参数格式有误，请检查 "
                + ", ".join(str(e["loc"][-1]) for e in exc.errors()[:4])
            },
            422,
        )

    @app.exception_handler(ValueError)
    @app.exception_handler(OSError)
    async def rejected(_, exc):
        return JSONResponse(
            {
                "error": str(exc)
                if type(exc) is ValueError
                else "配置或文件无法使用，请检查权限和格式"
            },
            400,
        )

    @app.get("/api/health")
    @app.get("/api/version")
    def health():
        return {"app": "LabMate", "version": __version__}

    @app.get("/api/courses")
    def list_courses():
        return list(courses(tasks.root).values())

    @app.post("/api/tasks")
    def create(body: NewTask):
        return tasks.create(body)

    @app.get("/api/tasks")
    def history():
        return tasks.db.all("tasks")

    @app.get("/api/tasks/{uid}")
    def detail(uid: str):
        return tasks.detail(uid)

    @app.patch("/api/tasks/{uid}")
    def archive(uid: str, body: Archive):
        with tasks.lock:
            row = tasks.db.get("tasks", checked(uid))
            if uid in tasks.active:
                raise HTTPException(409, "运行中不能归档")
            row["archived"] = body.archived
            return tasks.save(row)

    @app.post("/api/tasks/{uid}/run")
    @app.post("/api/tasks/{uid}/resume")
    def run(uid: str, body: Start):
        return tasks.start(uid, body)

    @app.post("/api/tasks/{uid}/cancel")
    def cancel(uid: str):
        return tasks.cancel(uid)

    @app.get("/api/skills")
    def skills():
        from ..skills import discover

        return discover()

    from .training import mount_training

    mount_training(app, tasks)
    mount_bench(app, tasks)
    mount_memory(app, tasks)
    mount_rag(app, tasks)
    mount_word(app, tasks)
    mount_media(app, tasks)
    mount_options(app, tasks)
    mount_evaluations(app, tasks)
    mount_reports(app, tasks)
    mount_events(app, tasks)
    mount_catalog(app, tasks)
    build = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    if (build / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=build / "assets"), name="assets")

        @app.get("/logo.svg", include_in_schema=False)
        def logo():
            return FileResponse(build / "logo.svg")

        @app.get("/", include_in_schema=False)
        @app.get("/task/{uid}/word", include_in_schema=False)
        @app.get("/task/{uid}", include_in_schema=False)
        @app.get("/{page}", include_in_schema=False)
        def spa(uid: str = "", page: str = ""):
            if uid:
                checked(uid)
            if page not in {
                "",
                "courses",
                "knowledge",
                "materials",
                "history",
                "settings",
                "evaluations",
                "memory",
                "bench",
                "rag",
                "training",
                "media",
            }:
                raise HTTPException(404, "页面不存在")
            return FileResponse(build / "index.html")

    return app
