from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import BACKEND_DIR, get_settings
from .db import get_session_factory
from .routers import (
    accounts,
    auth,
    dashboard,
    insights,
    meta,
    oauth,
    public_v1,
    reports,
    sync,
    tokens,
    users,
    weekly,
)
from .services.scheduler import scheduler
from .timeutil import naive_utcnow, now_msk

logger = logging.getLogger("director")

VERSION = "1.0.0"


def configure_logging() -> None:
    level = getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


def run_migrations() -> None:
    from alembic.config import Config

    from alembic import command

    settings = get_settings()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["sqlalchemy_url"] = settings.database_url
    command.upgrade(cfg, "head")


def _initial_seed() -> None:
    settings = get_settings()
    if not (settings.demo_mode and settings.seed_demo_on_startup):
        return
    from .demo_data import ensure_seed_users, seed_demo
    from .models import AdAccount, User

    session = get_session_factory()()
    try:
        if session.scalar(select(func.count()).select_from(User)) == 0:
            ensure_seed_users(session)
            session.commit()
        if session.scalar(select(func.count()).select_from(AdAccount)) == 0:
            logger.info("Seeding demo data (this may take a few seconds on first start)...")
            seed_demo(session)
            logger.info("Demo data is ready.")
    finally:
        session.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings = get_settings()
    if os.environ.get("AUTO_MIGRATE", "true").lower() in ("1", "true", "yes", "on"):
        run_migrations()
    _initial_seed()
    if settings.sync_scheduler_enabled:
        scheduler.start()
        logger.info("Daily scheduler started (00:00 %s)", settings.timezone)
    try:
        yield
    finally:
        await scheduler.stop()


app = FastAPI(
    title="Director API",
    version=VERSION,
    description=(
        "Сервис аналитики рекламы: объединяет данные Яндекс Директа и Яндекс Метрики, "
        "считает производные метрики, строит выводы и недельную динамику.\n\n"
        "Веб-интерфейс использует `/api/*` (JWT авторизация). "
        "Внешние системы используют read-only API `/v1/*` с Bearer API-токеном."
    ),
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url=None,
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "Retry-After"],
)


@app.middleware("http")
async def api_usage_middleware(request: Request, call_next):
    response = await call_next(request)
    rate = getattr(request.state, "rate_limit", None)
    if rate:
        response.headers["X-RateLimit-Limit"] = str(rate["limit"])
        response.headers["X-RateLimit-Remaining"] = str(max(0, int(rate["remaining"])))
    token_id = getattr(request.state, "api_token_id", None)
    if token_id and request.url.path.startswith("/v1"):
        from .models import ApiTokenUsage

        session = get_session_factory()()
        try:
            client_host = request.client.host if request.client else None
            session.add(
                ApiTokenUsage(
                    token_id=int(token_id),
                    method=request.method,
                    path=request.url.path[:255],
                    status_code=response.status_code,
                    ip=(client_host or "")[:64] or None,
                    created_at=naive_utcnow(),
                )
            )
            session.commit()
        except Exception:  # noqa: BLE001
            logger.exception("Failed to log API token usage")
            session.rollback()
        finally:
            session.close()
    return response


def _is_v1(request: Request) -> bool:
    return request.url.path.startswith("/v1")


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    detail = exc.detail
    headers = getattr(exc, "headers", None)
    if _is_v1(request):
        if isinstance(detail, dict) and "error" in detail:
            payload = detail
        else:
            code = {
                401: "unauthorized",
                403: "forbidden",
                404: "not_found",
                405: "method_not_allowed",
                422: "validation_error",
                429: "rate_limited",
            }.get(exc.status_code, "http_error")
            message = detail if isinstance(detail, str) else "Ошибка запроса"
            if message == "Not Found":
                message = "Ресурс не найден."
            payload = {"error": {"code": code, "message": message, "details": None}}
        return JSONResponse(status_code=exc.status_code, content=payload, headers=headers)
    if detail == "Not Found":
        detail = "Ресурс не найден."
    if detail == "Method Not Allowed":
        detail = "Метод не поддерживается."
    return JSONResponse(status_code=exc.status_code, content={"detail": detail}, headers=headers)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = [
        {
            "loc": ".".join(str(part) for part in err.get("loc", [])),
            "message": err.get("msg", "Некорректное значение"),
        }
        for err in exc.errors()
    ]
    if _is_v1(request):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Некорректные параметры запроса.",
                    "details": errors,
                }
            },
        )
    return JSONResponse(
        status_code=422,
        content={"detail": "Проверьте параметры запроса: некоторые значения указаны неверно.", "errors": errors},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    if _is_v1(request):
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error", "message": "Внутренняя ошибка сервера.", "details": None}},
        )
    return JSONResponse(status_code=500, content={"detail": "Внутренняя ошибка сервера. Попробуйте позже."})


app.include_router(auth.router)
app.include_router(users.router)
app.include_router(meta.router)
app.include_router(accounts.router)
app.include_router(oauth.router)
app.include_router(sync.router)
app.include_router(dashboard.router)
app.include_router(reports.router)
app.include_router(insights.router)
app.include_router(weekly.router)
app.include_router(tokens.router)
app.include_router(public_v1.router)


@app.get("/health", tags=["system"])
def health() -> JSONResponse:
    try:
        session = get_session_factory()()
        try:
            session.execute(text("SELECT 1"))
        finally:
            session.close()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Health check failed")
        return JSONResponse(status_code=503, content={"status": "error", "database": "unavailable", "detail": str(exc)})
    settings = get_settings()
    return JSONResponse(
        status_code=200,
        content={
            "status": "ok",
            "database": "ok",
            "version": VERSION,
            "time": now_msk().isoformat(),
            "timezone": settings.timezone,
            "demo_mode": settings.demo_mode,
        },
    )
