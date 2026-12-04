"""Remindly API. Phase 0: health checks only. Slack events and the check engine come later."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from remindly_core import __version__, db, redis_client
from remindly_core.config import Settings, get_settings
from remindly_core.discord_links import invite_url
from remindly_core.observability import configure_observability, get_logger

log = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_observability(settings, service="api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.engine = db.create_engine(settings)
        app.state.redis = redis_client.create_redis(settings)
        log.info("api.started", environment=settings.environment)
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await app.state.engine.dispose()

    app = FastAPI(
        title="Remindly API",
        version=__version__,
        lifespan=lifespan,
        # No public API docs in production.
        docs_url=None if settings.environment == "production" else "/docs",
        redoc_url=None,
        openapi_url=None if settings.environment == "production" else "/openapi.json",
    )

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        """Liveness: the process is up. Doesn't touch dependencies."""
        return {"status": "ok", "version": __version__}

    @app.get("/ready", tags=["health"])
    async def ready(request: Request) -> JSONResponse:
        """Readiness: Postgres and Redis are reachable."""
        checks: dict[str, Any] = {}
        try:
            await db.ping(request.app.state.engine)
            checks["database"] = "ok"
        except Exception as exc:
            log.warning("ready.database_failed", error=str(exc))
            checks["database"] = "unavailable"
        try:
            await redis_client.ping(request.app.state.redis)
            checks["redis"] = "ok"
        except Exception as exc:
            log.warning("ready.redis_failed", error=str(exc))
            checks["redis"] = "unavailable"
        ok = all(v == "ok" for v in checks.values())
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"status": "ok" if ok else "degraded", "checks": checks},
        )

    @app.get("/install/discord", tags=["install"], response_model=None)
    async def install_discord() -> RedirectResponse | JSONResponse:
        """Sends the admin to Discord's "Add to server" page.

        The website's "Add to Discord" button points here, so the permissions
        Remindly asks for are defined in one place (remindly_core.discord_links).
        """
        if not settings.discord_client_id:
            return JSONResponse(
                status_code=503,
                content={"error": "Discord install isn't configured (DISCORD_CLIENT_ID)."},
            )
        return RedirectResponse(invite_url(settings.discord_client_id), status_code=307)

    return app


app = create_app()
