"""Signing in to the dashboard with Slack.

"Sign in with Slack" is OpenID Connect, which is a different thing from the
install and connect flows in slack/: those ask for the scopes Remindly works
with, this one only asks who you are. Keeping them apart means opening the
dashboard doesn't demand permission to search your messages, and the sign-in
can't quietly become a way to widen a token.

You can only sign in to a workspace that has Remindly installed. There is no
password and no account: Slack says who you are, and the workspace comes from
the team you signed in to.
"""

from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_core import dashboard, sessions
from remindly_core.config import Settings
from remindly_core.models import Install, InstallStatus, Platform, Workspace
from remindly_core.observability import get_logger
from remindly_core.sessions import Session
from remindly_core.slack_links import SIGN_IN_SCOPES

log = get_logger(__name__)

LOGIN_PATH = "/auth/slack/login"
CALLBACK_PATH = "/auth/slack/callback"
LOGOUT_PATH = "/auth/logout"

AUTHORIZE_URL = "https://slack.com/openid/connect/authorize"
TOKEN_URL = "https://slack.com/api/openid.connect.token"  # noqa: S105 - a URL, not a secret
# Identity only. Not one of the scopes the app works with.
SCOPES = ",".join(SIGN_IN_SCOPES)
STATE_PREFIX = "dash:login:"
STATE_TTL_SECONDS = 600
HTTP_TIMEOUT_SECONDS = 10.0


def redirect_uri(settings: Settings) -> str:
    return f"{settings.public_api_url.rstrip('/')}{CALLBACK_PATH}"


def _landing(settings: Settings, *, error: str | None = None) -> str:
    base = settings.public_app_url.rstrip("/")
    return f"{base}/?{urlencode({'error': error})}" if error else base + "/"


async def exchange(settings: Settings, code: str) -> dict[str, Any]:
    """Swap the code for the identity claims. Raises on anything unexpected."""
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as client:
        response = await client.post(
            TOKEN_URL,
            data={
                "client_id": settings.slack_client_id or "",
                "client_secret": (
                    settings.slack_client_secret.get_secret_value()
                    if settings.slack_client_secret
                    else ""
                ),
                "code": code,
                "redirect_uri": redirect_uri(settings),
                "grant_type": "authorization_code",
            },
        )
    response.raise_for_status()
    body: dict[str, Any] = response.json()
    if not body.get("ok", False):
        raise ValueError(str(body.get("error") or "unknown"))
    return body


def claims(token_response: dict[str, Any]) -> tuple[str, str, str]:
    """(team id, user id, display name) out of the id_token's payload.

    Slack returns these at the top level of the token response as well as
    inside the signed id_token. We read the top level: the response came
    straight from Slack over TLS using our client secret, so there is no third
    party in between whose signature we would be checking.
    """
    user = str(token_response.get("sub") or "")
    team = str(token_response.get("https://slack.com/team_id") or "")
    name = str(token_response.get("name") or "")
    return team, user, name


class CurrentUser:
    """Resolves the session cookie, and refuses when there isn't a live one."""

    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        redis: Redis,
    ) -> None:
        self.settings = settings
        self.sessionmaker = sessionmaker
        self.redis = redis

    async def __call__(self, request: Request) -> Session:
        token = request.cookies.get(self.settings.session_cookie_name)
        session = await sessions.read(self.redis, token)
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in to see this.")
        return session

    async def admin(self, request: Request) -> Session:
        """The person who installed Remindly here, and nobody else."""
        session = await self(request)
        async with self.sessionmaker() as db:
            installer = await dashboard.installed_by(db, session.workspace_id)
        if installer is None or installer != session.external_user_id:
            raise HTTPException(
                status_code=403,
                detail="Only the person who installed Remindly can do this.",
            )
        return session


def create_router(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> APIRouter:
    router = APIRouter(tags=["auth"])

    @router.get(LOGIN_PATH, include_in_schema=False)
    async def login() -> RedirectResponse:
        """Send them to Slack to say who they are."""
        if not settings.slack_enabled:
            raise HTTPException(status_code=503, detail="Slack sign-in isn't configured.")
        state = secrets.token_urlsafe(24)
        await redis.set(STATE_PREFIX + state, "1", ex=STATE_TTL_SECONDS)
        query = urlencode(
            {
                "response_type": "code",
                "scope": SCOPES,
                "client_id": settings.slack_client_id or "",
                "state": state,
                "redirect_uri": redirect_uri(settings),
            }
        )
        return RedirectResponse(f"{AUTHORIZE_URL}?{query}", status_code=302)

    @router.get(CALLBACK_PATH, include_in_schema=False)
    async def callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> RedirectResponse:
        """Slack sends them back here. Everything that can go wrong ends up on
        the dashboard with a reason, never as a stack trace in the browser."""
        if error or not code or not state:
            return RedirectResponse(_landing(settings, error=error or "cancelled"), 302)
        # Single use: a state that can be replayed is not protecting anything.
        if not await redis.delete(STATE_PREFIX + state):
            log.warning("dashboard.login_state_unknown")
            return RedirectResponse(_landing(settings, error="expired"), 302)

        try:
            team_id, user_id, name = claims(await exchange(settings, code))
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("dashboard.login_failed", error=str(exc))
            return RedirectResponse(_landing(settings, error="slack"), 302)
        if not team_id or not user_id:
            return RedirectResponse(_landing(settings, error="slack"), 302)

        async with sessionmaker() as db:
            workspace = (
                await db.execute(
                    select(Workspace).where(
                        Workspace.platform == Platform.SLACK,
                        Workspace.external_id == team_id,
                    )
                )
            ).scalar_one_or_none()
            installed = workspace is not None and bool(
                (
                    await db.execute(
                        select(Install.id)
                        .where(
                            Install.workspace_id == workspace.id,
                            Install.status == InstallStatus.ACTIVE,
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
            )
        if workspace is None or not installed:
            # Signed in to Slack, but Remindly isn't in this workspace.
            return RedirectResponse(_landing(settings, error="not_installed"), 302)

        token = await sessions.start(
            redis,
            workspace_id=workspace.id,
            platform=Platform.SLACK,
            external_user_id=user_id,
            name=name,
            ttl_seconds=settings.session_ttl_hours * 3600,
        )
        log.info("dashboard.signed_in", workspace_id=str(workspace.id))
        response = RedirectResponse(_landing(settings), 302)
        set_session_cookie(response, settings, token)
        return response

    @router.post(LOGOUT_PATH, include_in_schema=False)
    async def logout(
        response: Response,
        remindly_session: str | None = Cookie(default=None, alias=settings.session_cookie_name),
    ) -> dict[str, bool]:
        await sessions.end(redis, remindly_session)
        clear_session_cookie(response, settings)
        return {"ok": True}

    return router


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.session_cookie_secure,
        # The dashboard is on another subdomain, so the cookie has to survive a
        # top-level redirect back from Slack. Lax does that; None would also
        # hand it to any site that can make the browser call us.
        samesite="lax",
        domain=settings.session_cookie_domain,
        path="/",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        settings.session_cookie_name,
        domain=settings.session_cookie_domain,
        path="/",
    )


__all__ = [
    "CALLBACK_PATH",
    "LOGIN_PATH",
    "LOGOUT_PATH",
    "CurrentUser",
    "claims",
    "clear_session_cookie",
    "create_router",
    "exchange",
    "redirect_uri",
    "set_session_cookie",
]
