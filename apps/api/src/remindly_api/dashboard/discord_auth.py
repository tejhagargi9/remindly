"""Dashboard sign-in with Discord.

Slack's flow is OpenID Connect; Discord's is plain OAuth2, so identity comes
from calling /users/@me rather than from a signed token. The shape is the
same: a single-use `state`, an exchange, then a session.

What differs is scope. A Slack sign-in belongs to one workspace — the one
whose Slack you used. A Discord sign-in belongs to a person who may be in
several servers that have Remindly, so this reads their guild list and keeps
every one Remindly is actually installed in. The dashboard then lets them
switch between those.

Neither scope reads a message. `identify` says who you are, `guilds` lists the
servers you're in — not their contents.
"""

from __future__ import annotations

import secrets
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.dashboard.auth import (
    STATE_PREFIX,
    STATE_TTL_SECONDS,
    _install_url,
    _landing,
    set_session_cookie,
    sign_in_keeping_the_other,
)
from remindly_core.config import Settings
from remindly_core.discord_links import API_BASE, TOKEN_URL, sign_in_url
from remindly_core.models import Install, InstallStatus, Platform, Workspace
from remindly_core.observability import get_logger

log = get_logger(__name__)

LOGIN_PATH = "/auth/discord/login"
CALLBACK_PATH = "/auth/discord/callback"

TIMEOUT = httpx.Timeout(10.0)
# Discord pages its guild list. Nobody signing in to a dashboard is in more
# servers than this, and asking for more would just be a slower sign-in.
GUILD_LIMIT = 200


def redirect_uri(settings: Settings) -> str:
    return f"{settings.public_api_url.rstrip('/')}{CALLBACK_PATH}"


async def exchange(
    settings: Settings, code: str, *, redirect_to: str | None = None
) -> dict[str, Any]:
    """Swap the code for an access token.

    `redirect_to` must be the redirect_uri the code was issued for: the sign-in
    callback by default, the install callback for a code from adding the bot.
    """
    assert settings.discord_client_secret is not None
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(
            TOKEN_URL,
            data={
                "client_id": settings.discord_client_id or "",
                "client_secret": settings.discord_client_secret.get_secret_value(),
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_to or redirect_uri(settings),
            },
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
    response.raise_for_status()
    return dict(response.json())


async def identity(access_token: str) -> tuple[str, str, list[str]]:
    """Who they are, and the ids of every server they're in.

    The token is used here and then dropped: Remindly has no reason to keep a
    credential that can list somebody's servers.
    """
    headers = {"authorization": f"Bearer {access_token}"}
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        me = await client.get(f"{API_BASE}/users/@me", headers=headers)
        me.raise_for_status()
        guilds = await client.get(
            f"{API_BASE}/users/@me/guilds", headers=headers, params={"limit": GUILD_LIMIT}
        )
        guilds.raise_for_status()
    user = me.json()
    user_id = str(user.get("id") or "")
    name = str(user.get("global_name") or user.get("username") or "")
    guild_ids = [str(g["id"]) for g in guilds.json() if g.get("id")]
    return user_id, name, guild_ids


def create_router(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> APIRouter:
    router = APIRouter(tags=["auth"])

    @router.get(LOGIN_PATH, include_in_schema=False)
    async def login() -> RedirectResponse:
        """Send them to Discord to say who they are."""
        if not (settings.discord_client_id and settings.discord_client_secret):
            raise HTTPException(status_code=503, detail="Discord sign-in isn't configured.")
        state = secrets.token_urlsafe(24)
        # Discord has no nonce; the state alone ties the callback to this
        # browser, and it is single use.
        await redis.set(STATE_PREFIX + state, "discord", ex=STATE_TTL_SECONDS)
        return RedirectResponse(
            sign_in_url(
                settings.discord_client_id, redirect_uri=redirect_uri(settings), state=state
            ),
            status_code=302,
        )

    @router.get(CALLBACK_PATH, include_in_schema=False)
    async def callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> RedirectResponse:
        """Discord sends them back here."""
        if error or not code or not state:
            return RedirectResponse(_landing(settings, error=error or "cancelled"), 302)
        if await redis.getdel(STATE_PREFIX + state) is None:
            log.warning("dashboard.login_state_unknown", platform="discord")
            return RedirectResponse(_landing(settings, error="expired"), 302)

        try:
            token_response = await exchange(settings, code)
            user_id, name, guild_ids = await identity(str(token_response["access_token"]))
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning("dashboard.login_failed", platform="discord", error=str(exc))
            return RedirectResponse(_landing(settings, error="discord"), 302)
        if not user_id:
            log.warning("dashboard.login_failed", platform="discord", error="no user id")
            return RedirectResponse(_landing(settings, error="discord"), 302)

        workspaces = await _installed_guilds(sessionmaker, guild_ids)
        if not workspaces:
            # They're signed in to Discord, but Remindly is in none of their
            # servers — or in none they share with it. Adding it is the fix.
            log.info("dashboard.login_not_installed", platform="discord")
            return RedirectResponse(_install_url(settings, "discord"), 302)

        token = await sign_in_keeping_the_other(
            redis,
            sessionmaker,
            cookie=request.cookies.get(settings.session_cookie_name),
            workspace_ids=workspaces,
            platform=Platform.DISCORD,
            external_user_id=user_id,
            name=name,
            ttl_seconds=settings.session_ttl_hours * 3600,
        )
        log.info("dashboard.signed_in", platform="discord", workspaces=len(workspaces))
        response = RedirectResponse(_landing(settings), 302)
        set_session_cookie(response, settings, token)
        return response

    return router


async def _installed_guilds(
    sessionmaker: async_sessionmaker[AsyncSession], guild_ids: list[str]
) -> list[uuid.UUID]:
    """The workspaces, in name order, for the guilds that actually have Remindly."""
    if not guild_ids:
        return []
    async with sessionmaker() as db:
        rows = (
            await db.execute(
                # Name is selected as well as ordered by: Postgres rejects a
                # DISTINCT whose ORDER BY isn't in the select list. A guild
                # with two install rows would otherwise appear twice.
                select(Workspace.id, Workspace.name)
                .join(Install, Install.workspace_id == Workspace.id)
                .where(
                    Workspace.platform == Platform.DISCORD,
                    Workspace.external_id.in_(guild_ids),
                    Install.status == InstallStatus.ACTIVE,
                )
                .order_by(Workspace.name)
                .distinct()
            )
        ).all()
    return [row[0] for row in rows]
