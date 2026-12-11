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

import base64
import json
import secrets
import uuid
from collections.abc import Sequence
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
ISSUER = "https://slack.com"
TOKEN_URL = "https://slack.com/api/openid.connect.token"  # noqa: S105 - a URL, not a secret
# Identity only. Not one of the scopes the app works with.
SCOPES = ",".join(SIGN_IN_SCOPES)
STATE_PREFIX = "dash:login:"
STATE_TTL_SECONDS = 600
HTTP_TIMEOUT_SECONDS = 10.0


def redirect_uri(settings: Settings) -> str:
    return f"{settings.public_api_url.rstrip('/')}{CALLBACK_PATH}"


def _landing(settings: Settings, *, error: str | None = None) -> str:
    """The dashboard page. An error rides along as ?error= for it to explain.

    On success it carries ?signed_in=1, which says only that a session was
    created. If the dashboard then gets a 401 it knows the cookie never came
    back — a blocked third-party cookie, rather than someone who never signed
    in — and the two look identical without it.
    """
    base = settings.public_app_url.rstrip("/") + "/" + settings.dashboard_path.strip("/")
    base = base.rstrip("/") or settings.public_app_url.rstrip("/")
    query = urlencode({"error": error} if error else {"signed_in": "1"})
    return f"{base}/?{query}"


def _install_url(settings: Settings, platform: str) -> str:
    """This API's own install route for a platform ("slack" or "discord").

    Where a sign-in goes when Remindly isn't installed: the route sends on to
    the platform's Allow / Add to server page, which is what actually fixes it.
    """
    return f"{settings.public_api_url.rstrip('/')}/install/{platform}"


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


def id_token_payload(id_token: str) -> dict[str, Any]:
    """The claims inside the id_token Slack returned.

    The signature isn't checked, and that is the OpenID Connect rule rather
    than a shortcut (Core 1.0, section 3.1.3.7): this token came straight from
    Slack's token endpoint, over TLS, in answer to a request carrying our
    client secret, so TLS has already established who sent it. The audience
    and issuer are still checked, in `claims`.
    """
    try:
        _, payload, _ = id_token.split(".")
        padded = payload + "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"unreadable id_token: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("unreadable id_token: not an object")
    return data


def claims(
    settings: Settings, token_response: dict[str, Any], *, nonce: str
) -> tuple[str, str, str]:
    """(team id, user id, display name), from the id_token.

    Slack puts who you are inside the id_token, not at the top level of the
    response — which carries little more than `ok`, the access token and the
    id_token itself.
    """
    payload = id_token_payload(str(token_response.get("id_token") or ""))
    if payload.get("iss") != ISSUER:
        raise ValueError(f"id_token from an unexpected issuer: {payload.get('iss')!r}")
    audience = payload.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if settings.slack_client_id not in audiences:
        raise ValueError("id_token was issued to a different app")
    if not secrets.compare_digest(str(payload.get("nonce") or ""), nonce):
        raise ValueError("id_token was issued for a different sign-in (nonce)")
    user = str(payload.get("sub") or payload.get("https://slack.com/user_id") or "")
    team = str(payload.get("https://slack.com/team_id") or "")
    name = str(payload.get("name") or payload.get("given_name") or "")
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

    async def admin(self, request: Request, workspace: uuid.UUID | None = None) -> Session:
        """The person who installed Remindly *here*, and nobody else.

        Checked against the workspace being acted on, not the session's
        default: being the admin of one server says nothing about another.
        """
        session = await self(request)
        if workspace is not None and not session.may_view(workspace):
            raise HTTPException(status_code=403, detail="Not your workspace.")
        async with self.sessionmaker() as db:
            target = await db.get(Workspace, workspace or session.workspace_id)
            installer = None if target is None else await dashboard.installed_by(db, target.id)
        # Compared against who you are *on that workspace's platform*: one
        # session can hold a Slack identity and a Discord one.
        me_here = None if target is None else session.user_id_on(target.platform)
        if installer is None or me_here is None or installer != me_here:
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
        # `state` ties the callback to this browser; `nonce` comes back inside
        # the id_token and ties the token to this sign-in, so an old token
        # can't be replayed into a new one.
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        await redis.set(STATE_PREFIX + state, nonce, ex=STATE_TTL_SECONDS)
        query = urlencode(
            {
                "response_type": "code",
                "scope": SCOPES,
                "client_id": settings.slack_client_id or "",
                "state": state,
                "nonce": nonce,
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
        nonce = await redis.getdel(STATE_PREFIX + state)
        if nonce is None:
            log.warning("dashboard.login_state_unknown")
            return RedirectResponse(_landing(settings, error="expired"), 302)

        try:
            team_id, user_id, name = claims(
                settings, await exchange(settings, code), nonce=str(nonce)
            )
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("dashboard.login_failed", error=str(exc))
            return RedirectResponse(_landing(settings, error="slack"), 302)
        if not team_id or not user_id:
            # Never silently: this is exactly the failure that's hard to see.
            log.warning("dashboard.login_failed", error="no team or user in the id_token")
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
            # Signed in to Slack, but Remindly isn't in this workspace (never
            # added, or its data was deleted). Signing in can't fix that, so go
            # on to the step that does instead of stopping at an error.
            log.info("dashboard.login_not_installed", platform="slack")
            return RedirectResponse(_install_url(settings, "slack"), 302)

        token = await sign_in_keeping_the_other(
            redis,
            sessionmaker,
            cookie=request.cookies.get(settings.session_cookie_name),
            workspace_ids=[workspace.id],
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


async def sign_in_keeping_the_other(
    redis: Redis,
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    cookie: str | None,
    workspace_ids: Sequence[uuid.UUID],
    platform: Platform,
    external_user_id: str,
    name: str,
    ttl_seconds: int,
) -> str:
    """Sign in without signing out of the other platform.

    Somebody who connected Slack and Discord should see both and switch
    between them, not see whichever they signed in to last. So this keeps the
    workspaces the browser already had on the *other* platform, and replaces
    the ones on this one — signing in to Slack again re-states which Slack
    workspaces you're entitled to, so a workspace you've since left shouldn't
    survive the re-statement.

    Which workspace belongs to which platform is a question for the database,
    which is why this lives here and not in the session store.
    """
    existing = await sessions.read(redis, cookie)
    keep: list[uuid.UUID] = []
    identities: dict[Platform, str] = {}
    if existing is not None:
        identities = {p: u for p, u in existing.identities.items() if p != platform}
        if existing.workspace_ids and identities:
            async with sessionmaker() as db:
                keep = list(
                    (
                        await db.execute(
                            select(Workspace.id).where(
                                Workspace.id.in_(existing.workspace_ids),
                                Workspace.platform != platform,
                            )
                        )
                    ).scalars()
                )
    token = await sessions.start(
        redis,
        workspace_id=workspace_ids[0],
        platform=platform,
        external_user_id=external_user_id,
        name=name,
        ttl_seconds=ttl_seconds,
        workspace_ids=[*workspace_ids[1:], *keep],
        identities=identities,
    )
    # The old token is dropped rather than left alive: a sign-in shouldn't
    # leave a second, narrower token working.
    if existing is not None:
        await sessions.end(redis, cookie)
    return token


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.session_cookie_secure,
        # Lax in production, where the dashboard and the API share a site. See
        # session_cookie_samesite for why local development needs "none".
        samesite=settings.session_cookie_samesite,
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
    "id_token_payload",
    "redirect_uri",
    "set_session_cookie",
]
