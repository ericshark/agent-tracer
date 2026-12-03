import asyncio
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api import (
    alerts,
    auth,
    compare,
    datasets,
    evaluators,
    experiments,
    ingest,
    live,
    orgs,
    projects,
    replays,
    scores,
    search,
    sessions,
    shares,
    traces,
)
from app.api.deps import SESSION_COOKIE
from app.config import get_settings
from app.core import handlers  # noqa: F401  (registers job handlers)
from app.core.jobs import notify, worker_loop
from app.core.llm import close_http_client
from app.core.retention import retention_loop
from app.db import get_engine
from app.logging_config import configure_logging, request_id_var

logger = logging.getLogger("agent_tracer")

_WEAK_SECRET_KEYS = frozenset(
    {
        "dev-only-secret-change-me",
        "change-me-to-a-long-random-string",
    }
)
_MIN_PROD_SECRET_LENGTH = 32
_SHUTDOWN_TIMEOUT_SECONDS = 15
_DATASET_IMPORT_RE = re.compile(r"^/api/datasets/[^/]+/import$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def validate_production_secret(secret_key: str) -> None:
    if secret_key in _WEAK_SECRET_KEYS or len(secret_key) < _MIN_PROD_SECRET_LENGTH:
        raise RuntimeError(
            "SECRET_KEY must be set to a strong random value (>= 32 chars) in production"
        )


def _needs_body_limit(path: str, method: str) -> bool:
    if method not in {"POST", "PUT", "PATCH"}:
        return False
    return path.startswith("/v1/") or bool(_DATASET_IMPORT_RE.match(path))


class MaxBodySizeMiddleware:
    """Pure-ASGI streaming body-size limiter for ingest and dataset import routes.

    Checks `Content-Length` safely (catching invalid values) AND counts streamed
    bytes per chunk before FastAPI/Pydantic reads or parses the payload.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _needs_body_limit(
            scope.get("path", ""), scope.get("method", "")
        ):
            await self.app(scope, receive, send)
            return

        max_bytes = get_settings().max_ingest_body_bytes
        for name, value in scope.get("headers") or ():
            if name.lower() == b"content-length":
                try:
                    content_length = int(value.decode("latin-1").strip())
                except ValueError:
                    break
                if content_length > max_bytes:
                    response = JSONResponse(
                        {"detail": "Ingest payload too large"},
                        status_code=413,
                    )
                    await response(scope, receive, send)
                    return
                break

        chunks: list[bytes] = []
        total = 0
        disconnected = False
        while True:
            message: Message = await receive()
            msg_type = message.get("type")
            if msg_type == "http.disconnect":
                disconnected = True
                break
            if msg_type != "http.request":
                continue
            body = message.get("body", b"")
            if body:
                total += len(body)
                if total > max_bytes:
                    response = JSONResponse(
                        {"detail": "Ingest payload too large"},
                        status_code=413,
                    )
                    await response(scope, receive, send)
                    return
                chunks.append(body)
            if not message.get("more_body", False):
                break

        index = 0
        count = len(chunks)

        async def replay_receive() -> Message:
            nonlocal index
            if index < count:
                chunk = chunks[index]
                index += 1
                return {
                    "type": "http.request",
                    "body": chunk,
                    "more_body": index < count,
                }
            if count == 0 and index == 0:
                index = 1
                if disconnected:
                    return {"type": "http.disconnect"}
                return {"type": "http.request", "body": b"", "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)


async def _stop_task(task: asyncio.Task, name: str) -> None:
    try:
        await asyncio.wait_for(task, timeout=_SHUTDOWN_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.warning("%s did not stop within %ss; cancelling", name, _SHUTDOWN_TIMEOUT_SECONDS)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level, settings.environment)
    logger.info("Agent Tracer API starting (env=%s)", settings.environment)
    if settings.environment == "production":
        validate_production_secret(settings.secret_key)
    stop = asyncio.Event()
    worker: asyncio.Task | None = None
    if settings.worker_mode == "inline" and settings.environment != "test":
        worker = asyncio.create_task(worker_loop(stop, settings.worker_concurrency))
    app.state.worker_task = worker
    retention = (
        asyncio.create_task(retention_loop(stop))
        if settings.environment != "test"
        else None
    )
    try:
        yield
    finally:
        stop.set()
        if worker is not None:
            notify()
            await _stop_task(worker, "Inline job worker")
        if retention is not None:
            await _stop_task(retention, "Retention loop")
        app.state.worker_task = None
        await close_http_client()
        await get_engine().dispose()
        logger.info("Agent Tracer API stopped")


def create_app() -> FastAPI:
    settings = get_settings()
    docs_enabled = settings.environment != "production" or settings.public_api_docs
    app = FastAPI(
        title="Agent Tracer API",
        version="0.1.0",
        description="Debug and understand AI-agent executions.",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    # Middleware order (outermost -> innermost):
    # security_headers_and_logging -> CORSMiddleware -> MaxBodySizeMiddleware -> Router
    app.add_middleware(MaxBodySizeMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers_and_logging(request: Request, call_next):
        start = time.perf_counter()
        incoming_id = (request.headers.get("x-request-id") or "").strip()
        request_id = incoming_id if _REQUEST_ID_RE.match(incoming_id) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        try:
            is_write = request.method not in {"GET", "HEAD", "OPTIONS"}
            is_browser = SESSION_COOKIE in request.cookies or request.url.path.startswith(
                "/api/auth/"
            )
            if is_write and is_browser and request.url.path.startswith("/api/"):
                if request.headers.get("origin") not in settings.cors_origin_list:
                    response = JSONResponse(
                        {"detail": "Unapproved browser origin"}, status_code=403
                    )
                    response.headers["X-Request-ID"] = request_id
                    return response
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            if request.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            duration_ms = (time.perf_counter() - start) * 1000
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "no-referrer")
            path = getattr(request.scope.get("route"), "path", "<unmatched>")
            if path not in ("/healthz", "/readyz"):
                logger.info(
                    "%s %s -> %s (%.1fms)",
                    request.method,
                    path,
                    response.status_code,
                    duration_ms,
                )
            return response
        finally:
            request_id_var.reset(token)

    app.include_router(auth.router)
    app.include_router(orgs.router)
    app.include_router(projects.router)
    app.include_router(traces.router)
    app.include_router(sessions.router)
    app.include_router(search.router)
    app.include_router(ingest.router)
    app.include_router(live.router)
    app.include_router(replays.router)
    app.include_router(compare.router)
    app.include_router(shares.router)
    app.include_router(scores.router)
    app.include_router(datasets.router)
    app.include_router(evaluators.router)
    app.include_router(experiments.router)
    app.include_router(alerts.router)

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict:
        """Liveness: the process is up."""
        return {"status": "ok"}

    @app.get("/readyz", tags=["health"])
    async def readyz() -> dict:
        """Readiness: the database is reachable and inline worker (if active) is alive."""
        try:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception as exc:
            logger.error("Readiness check failed: %s", exc)
            raise HTTPException(status_code=503, detail="database unavailable") from exc
        if get_settings().worker_mode == "inline":
            worker_task = getattr(app.state, "worker_task", None)
            if worker_task is not None and worker_task.done():
                logger.error("Readiness check failed: inline worker is not running")
                raise HTTPException(status_code=503, detail="background worker unavailable")
        return {"status": "ready"}

    return app


app = create_app()
