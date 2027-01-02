"""Web application with versioned account storage and server-side authentication."""

import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from webapp.backend.auth import AuthError, AuthService
from webapp.backend.auth_routes import router as auth_router
from webapp.backend.database import Database
from webapp.backend.assets import AssetStore
from webapp.backend.errors import ServiceError
from webapp.backend.generation_routes import router as generation_router
from webapp.backend.generation_settings import GenerationSettings
from webapp.backend.jobs import JobStore
from webapp.backend.http_safety import BodyLimitMiddleware
from webapp.backend.legacy import sources as legacy_sources
from webapp.backend.records_routes import router as records_router
from webapp.backend.server_config import ServerConfig
from webapp.backend.quota_service import QuotaService
from webapp.backend.r2_storage import R2CopyWorker, R2Settings, R2Store
from webapp.backend.settings_routes import router as settings_router
from webapp.backend.settings import PROJECT_ROOT, WebSettings
from webapp.backend.style_library import router as style_router
from webapp.backend.worker import Supervisor
from webapp.backend.monitor import Monitor, router as monitor_router

API_VERSION = "0.2.0"
logger = logging.getLogger(__name__)


def create_app(settings: WebSettings | None = None, frontend_dir: Path | None = None,
               bootstrap_password: str | None = None,
               generation_settings: GenerationSettings | None = None, start_worker: bool = True) -> FastAPI:
    settings = settings or WebSettings.from_env()
    generation_settings = generation_settings or GenerationSettings.from_env()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        legacy_root, legacy_log = legacy_sources()
        data_root = settings.data_dir.resolve()
        if (data_root.is_relative_to(legacy_root) or legacy_root.is_relative_to(data_root)
                or legacy_log.is_relative_to(data_root)):
            raise ValueError("Web 数据目录必须与桌面数据目录分离")
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        db = Database(settings.data_dir / "accounts.sqlite3")
        db.migrate()
        auth = AuthService(db, settings.session_seconds)
        auth.initialize_admin(bootstrap_password if bootstrap_password is not None
                              else os.environ.get("NB_WEB_ADMIN_PASSWORD"))
        server_config = ServerConfig(db, generation_settings)
        current_config = server_config.current()
        application.state.server_config = server_config
        application.state.quota_service = QuotaService(server_config)
        application.state.generation_settings = current_config
        application.state.auth = auth
        r2 = None
        try:
            r2_settings = R2Settings.from_env()
            if r2_settings:
                r2 = R2Store.from_settings(r2_settings)
        except Exception:
            logger.warning("R2 configuration unavailable. Using local image storage.")
        application.state.r2_store = r2
        assets = AssetStore(db, settings.data_dir / "assets", current_config, r2.settings.target if r2 else None)
        jobs = JobStore(db, assets, current_config)
        jobs.expire()
        application.state.assets = assets
        application.state.jobs = jobs
        monitor = Monitor(jobs)
        application.state.monitor = monitor
        supervisor = Supervisor(settings, current_config, jobs,
                                config_source=server_config.for_job) if start_worker else None
        r2_worker = R2CopyWorker(assets, r2) if r2 and start_worker else None
        if supervisor:
            supervisor.start()
        if r2_worker:
            r2_worker.start()
        try:
            monitor.thread.start()
            yield
        finally:
            monitor.stop()
            if r2_worker:
                r2_worker.stop()
            if supervisor:
                supervisor.stop()

    application = FastAPI(title="AI 效果图创作工作台", version=API_VERSION, lifespan=lifespan,
                          docs_url=None, redoc_url=None, openapi_url=None)
    application.state.settings = settings
    application.state.generation_settings = generation_settings

    @application.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request.state.request_id = uuid4().hex
        try:
            host = request.headers.get("host", "")
            parsed = urlsplit("//" + host)
            _ = parsed.port
            allowed = {urlsplit(origin).hostname for origin in settings.allowed_origins}
            valid_host = (parsed.hostname in allowed and not parsed.username and not parsed.password
                          and not parsed.path and not parsed.query and not parsed.fragment)
        except ValueError:
            valid_host = False
        if not valid_host:
            response = JSONResponse({"error": {"code": "host_rejected", "message": "请求主机不受信任"}}, status_code=400)
        else:
            response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        r2_store = getattr(application.state, "r2_store", None)
        r2_origin = f" {r2_store.settings.endpoint}" if r2_store else ""
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            f"img-src 'self' data: blob:{r2_origin}; connect-src 'self'; object-src 'none'; "
            "base-uri 'self'; frame-ancestors 'none'; form-action 'self'")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif response.status_code == 200 and re.fullmatch(r"/assets/[\w-]+-[\w-]{8}\.webp", request.url.path):
            # Vite's hashed public lesson images change URL whenever their contents change.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    def error_response(request: Request, status: int, code: str, message: str) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        headers = {"X-Request-ID": request_id} if request_id else None
        return JSONResponse(status_code=status, headers=headers,
                            content={"error": {"code": code, "message": message, "request_id": request_id}})

    @application.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        message = "资源不存在" if exc.status_code == 404 else "请求无法完成"
        return error_response(request, exc.status_code, "http_error", message)

    @application.exception_handler(AuthError)
    async def auth_error(request: Request, exc: AuthError):
        return error_response(request, exc.status, exc.code, exc.message)

    @application.exception_handler(ServiceError)
    async def service_error(request: Request, exc: ServiceError):
        return error_response(request, exc.status, exc.code, exc.message)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return error_response(request, 422, "validation_error", "请求参数无效")

    @application.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        return error_response(request, 500, "internal_error", "服务暂时无法完成请求")

    @application.get("/api/health")
    async def health():
        return {"status": "ok", "service": "ai-workbench", "version": API_VERSION}

    application.include_router(auth_router)
    application.include_router(monitor_router)
    application.include_router(generation_router)
    application.include_router(records_router)
    application.include_router(settings_router)
    application.include_router(style_router)
    application.add_middleware(BodyLimitMiddleware, upload_limit=generation_settings.max_upload_bytes)

    # Serve a production build when present. Development uses Vite's /api proxy.
    dist = frontend_dir if frontend_dir is not None else PROJECT_ROOT / "webapp" / "frontend" / "dist"
    if dist.is_dir():
        application.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return application


app = create_app()
