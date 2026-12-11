"""Finishing "Add to Discord": record the server, and sign the person in.

The install link asks for the bot and for `identify guilds` together, so the
code Discord sends back here says who added Remindly and which servers they're
in: everything "Sign in with Discord" would establish. Signing them in now
spares them a second Discord screen straight after the first.

The server itself is recorded by the bot, because only the bot can see its
channels. A new server arrives as a guild-join event. A server the bot never
left — as after "Delete everything" — doesn't, so this asks the bot over Redis
and waits briefly for the record to appear.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
from fastapi.responses import RedirectResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.dashboard.auth import (
    _landing,
    set_session_cookie,
    sign_in_keeping_the_other,
)
from remindly_api.dashboard.discord_auth import _installed_guilds, exchange, identity
from remindly_core.config import Settings
from remindly_core.discord_links import RESYNC_CHANNEL
from remindly_core.models import Platform
from remindly_core.observability import get_logger

log = get_logger(__name__)

# How long to wait for the bot to record the server. It's usually well under a
# second; past this the person still lands on "You're connected", unsigned.
WAIT_SECONDS = 6.0
POLL_SECONDS = 0.5


async def finish_install(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    *,
    callback_url: str,
    code: str | None,
    error: str | None,
    guild_id: str | None,
    cookie: str | None,
) -> RedirectResponse:
    app_url = settings.public_app_url.rstrip("/")
    if error or code is None:
        # Cancelled on Discord's screen: back to the dashboard, which explains
        # and offers to add it again. Nothing was installed, so claim nothing.
        log.info("discord.install_not_completed", reason=error or "no_code")
        return RedirectResponse(_landing(settings, error="install_cancelled"), 303)

    connected = RedirectResponse(f"{app_url}/connected?platform=discord", 303)
    if guild_id:
        try:
            await redis.publish(RESYNC_CHANNEL, guild_id)
        except Exception:
            log.exception("discord.resync_publish_failed")

    if settings.discord_client_secret is None:
        return connected  # Sign-in isn't configured; the install still worked.
    try:
        token_response = await exchange(settings, code, redirect_to=callback_url)
        user_id, name, guild_ids = await identity(str(token_response["access_token"]))
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        # The bot was added either way; only the sign-in shortcut failed.
        log.warning("discord.install_sign_in_failed", error=str(exc))
        return connected
    if not user_id:
        return connected

    # The server they just added, or failing that any of theirs with Remindly.
    wanted = [guild_id] if guild_id else guild_ids
    workspaces = await _wait_for(sessionmaker, wanted)
    if guild_id and workspaces:
        # Sign in to every server of theirs that has Remindly, not only this one.
        workspaces = await _installed_guilds(sessionmaker, guild_ids) or workspaces
    if not workspaces:
        log.warning("discord.install_not_recorded", guild_id=guild_id)
        return connected

    token = await sign_in_keeping_the_other(
        redis,
        sessionmaker,
        cookie=cookie,
        workspace_ids=workspaces,
        platform=Platform.DISCORD,
        external_user_id=user_id,
        name=name,
        ttl_seconds=settings.session_ttl_hours * 3600,
    )
    log.info("dashboard.signed_in", platform="discord", via="discord_install")
    set_session_cookie(connected, settings, token)
    return connected


async def _wait_for(
    sessionmaker: async_sessionmaker[AsyncSession], guild_ids: list[str]
) -> list[uuid.UUID]:
    waited = 0.0
    while True:
        found = await _installed_guilds(sessionmaker, guild_ids)
        if found or waited >= WAIT_SECONDS:
            return found
        await asyncio.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
