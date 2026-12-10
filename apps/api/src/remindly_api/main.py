"""Remindly API: health checks, the install links, the Slack app, the dashboard
(sign-in and its numbers), and the check engine (/internal/*, called by the
Discord bot and the Slack app)."""

from __future__ import annotations

import hmac
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from remindly_api import dashboard, slack
from remindly_core import __version__, db, redis_client
from remindly_core.check import (
    CheckRequest,
    CheckResult,
    EvidenceSource,
    EvidenceSourceError,
    WorkspaceNotFound,
    record_feedback,
    run_check,
)
from remindly_core.config import Settings, get_settings
from remindly_core.crypto import TokenCipher
from remindly_core.discord_links import invite_url
from remindly_core.models import FeedbackAction, Platform
from remindly_core.observability import configure_observability, get_logger
from remindly_core.slack_links import install_url as slack_install_url

log = get_logger(__name__)

# Registered on the Discord application's OAuth2 page: Discord refuses any
# redirect_uri it has not been told about.
DISCORD_CALLBACK_PATH = "/install/discord/callback"


class FeedbackBody(BaseModel):
    action: FeedbackAction


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_observability(settings, service="api")

    # Built here, not in lifespan: both connect lazily, and the Slack app needs
    # them to exist before its routes can be registered.
    engine = db.create_engine(settings)
    sessionmaker = db.create_sessionmaker(engine)
    redis = redis_client.create_redis(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        log.info(
            "api.started",
            environment=settings.environment,
            slack_enabled=settings.slack_enabled,
        )
        try:
            yield
        finally:
            await redis.aclose()
            await engine.dispose()

    app = FastAPI(
        title="Remindly API",
        version=__version__,
        lifespan=lifespan,
        # No public API docs in production.
        docs_url=None if settings.environment == "production" else "/docs",
        redoc_url=None,
        openapi_url=None if settings.environment == "production" else "/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = sessionmaker
    app.state.redis = redis

    @app.get("/", tags=["health"])
    async def root() -> dict[str, str]:
        """Says what's answering, so the bare domain isn't a 404."""
        return {"service": "remindly-api", "version": __version__}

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
        return RedirectResponse(
            invite_url(
                settings.discord_client_id,
                redirect_uri=f"{settings.public_api_url.rstrip('/')}{DISCORD_CALLBACK_PATH}",
            ),
            status_code=307,
        )

    @app.get(DISCORD_CALLBACK_PATH, tags=["install"], response_model=None)
    async def discord_installed(
        code: str | None = None, error: str | None = None
    ) -> RedirectResponse:
        """Where Discord returns the admin once they've added Remindly.

        There is nothing to exchange the code for: the bot is recorded when it
        joins the guild, over the gateway. This exists so that authorising ends
        somewhere that says what to do next, rather than on Discord's own
        screen. The code is dropped here rather than carried into the website.
        """
        app_url = settings.public_app_url.rstrip("/")
        if error or code is None:
            # Cancelled, or Discord sent us back without one. Either way there
            # is nothing to celebrate, so don't claim an install happened.
            return RedirectResponse(f"{app_url}/#install", status_code=303)
        return RedirectResponse(f"{app_url}/connected?platform=discord", status_code=303)

    @app.get("/install/slack", tags=["install"], response_model=None)
    async def install_slack() -> RedirectResponse | JSONResponse:
        """Sends the person into Slack's OAuth flow.

        The same link installs Remindly for a workspace and connects an
        individual member, so the website's "Add to Slack" button and the
        "connect your account" prompt both point here.
        """
        if not settings.slack_enabled:
            return JSONResponse(
                status_code=503,
                content={
                    "error": "Slack isn't configured.",
                    "missing": settings.missing_slack_settings(),
                },
            )
        return RedirectResponse(slack_install_url(settings.public_api_url), status_code=307)

    cipher: TokenCipher | None = None
    if settings.slack_enabled:
        cipher = TokenCipher.from_settings(settings)
        app.include_router(
            slack.create_router(slack.build_slack_app(settings, sessionmaker, redis, cipher))
        )
    else:
        log.warning("api.slack_disabled", missing=settings.missing_slack_settings())

    # The dashboard is a separate origin calling this one with a cookie, so it
    # needs naming explicitly: credentialed requests may not use a wildcard.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.dashboard_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        # ngrok-skip-browser-warning is for development: a free tunnel answers
        # browser-looking requests with its own warning page, which carries no
        # CORS headers, so the dashboard sends the header that skips it.
        allow_headers=["content-type", "ngrok-skip-browser-warning"],
    )
    app.include_router(dashboard.auth.create_router(settings, sessionmaker, redis))
    if settings.discord_client_id and settings.discord_client_secret:
        app.include_router(dashboard.discord_auth.create_router(settings, sessionmaker, redis))
    app.include_router(dashboard.routes.create_router(settings, sessionmaker, redis))

    async def evidence_source(body: CheckRequest) -> EvidenceSource | None:
        """Where this check's evidence comes from.

        None means the engine's default, the workspace's stored memory (Discord).
        A Slack check searches Slack live as the person who asked, so it needs
        their token; `build_source` raises when they haven't connected.
        """
        if body.platform != Platform.SLACK:
            return None
        if cipher is None:
            raise HTTPException(503, "Slack isn't configured on this server")
        return await slack.build_source(
            settings,
            sessionmaker,
            cipher,
            redis,
            user_id=body.user_external_id,
            # The workspace's external id is already the key an install is
            # stored under: the team id, or the enterprise id for an org-wide
            # install. Either way, passing it here finds the same row.
            team_id=body.workspace_external_id,
        )

    async def internal_only(
        x_internal_token: Annotated[str | None, Header()] = None,
    ) -> None:
        """/internal/* is for Remindly's own services, never the public."""
        expected = settings.internal_api_token
        if expected is None:
            if settings.environment in ("development", "test"):
                return  # local dev without a token configured
            raise HTTPException(503, "INTERNAL_API_TOKEN isn't configured")
        if x_internal_token is None or not hmac.compare_digest(
            x_internal_token, expected.get_secret_value()
        ):
            raise HTTPException(401, "Invalid internal token")

    @app.post(
        "/internal/check",
        tags=["check"],
        dependencies=[Depends(internal_only)],
        response_model=CheckResult,
    )
    async def check(body: CheckRequest, request: Request) -> CheckResult:
        """Check a draft against the team's memory. The draft is not stored."""
        try:
            source = await evidence_source(body)
            return await run_check(
                request.app.state.sessionmaker,
                settings,
                body,
                source=source,
                redis=request.app.state.redis,
            )
        except WorkspaceNotFound as exc:
            raise HTTPException(404, "Remindly isn't installed in this workspace") from exc
        except EvidenceSourceError as exc:
            # The person has to act (connect, reconnect, ask an admin). 409 so a
            # caller can tell this apart from "the check failed".
            raise HTTPException(409, exc.hint) from exc

    @app.post(
        "/internal/nudges/{nudge_id}/feedback",
        tags=["check"],
        dependencies=[Depends(internal_only)],
        status_code=204,
    )
    async def nudge_feedback(nudge_id: uuid.UUID, body: FeedbackBody, request: Request) -> None:
        """Added / dismissed / not useful: quiets kinds of nudge a user keeps dismissing."""
        if not await record_feedback(request.app.state.sessionmaker, nudge_id, body.action):
            raise HTTPException(404, "Nudge not found")

    return app


app = create_app()
