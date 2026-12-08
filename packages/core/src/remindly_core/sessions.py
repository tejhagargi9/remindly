"""Dashboard sign-in sessions, kept in Redis.

An opaque random token rather than a JWT, for two reasons. Signing out has to
actually sign you out, and a self-contained token can only be made to look
signed-out by keeping a list of the ones you've thrown away — at which point
you have this, with extra steps. And wiping a workspace's data has to end its
sessions too, which means being able to find them.

The cookie holds the token; Redis holds a hash of it, so a dump of Redis is
not a pile of working credentials.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from redis.asyncio import Redis

from remindly_core.models import Platform
from remindly_core.observability import get_logger

log = get_logger(__name__)

PREFIX = "dash:session:"
INDEX_PREFIX = "dash:sessions:"  # workspace id -> the keys of its live sessions
TOKEN_BYTES = 32


@dataclass(frozen=True)
class Session:
    """Who is signed in, and to which workspace."""

    workspace_id: uuid.UUID
    platform: Platform
    external_user_id: str
    name: str
    started_at: datetime


def _key(token: str) -> str:
    return PREFIX + hashlib.sha256(token.encode()).hexdigest()


def _index(workspace_id: uuid.UUID) -> str:
    return f"{INDEX_PREFIX}{workspace_id}"


async def start(
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    platform: Platform,
    external_user_id: str,
    name: str,
    ttl_seconds: int,
) -> str:
    """Sign someone in. Returns the token to put in their cookie."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    key = _key(token)
    payload = json.dumps(
        {
            "w": str(workspace_id),
            "p": platform.value,
            "u": external_user_id,
            "n": name,
            "t": datetime.now(UTC).isoformat(),
        }
    )
    pipe = redis.pipeline()
    pipe.set(key, payload, ex=ttl_seconds)
    pipe.sadd(_index(workspace_id), key)
    # The index outlives any one session, but not for ever.
    pipe.expire(_index(workspace_id), ttl_seconds * 2)
    await pipe.execute()
    return token


async def read(redis: Redis, token: str | None) -> Session | None:
    """The session behind a cookie, or None if it's missing, expired or junk."""
    if not token:
        return None
    raw = await redis.get(_key(token))
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        return Session(
            workspace_id=uuid.UUID(data["w"]),
            platform=Platform(data["p"]),
            external_user_id=str(data["u"]),
            name=str(data.get("n") or ""),
            started_at=datetime.fromisoformat(data["t"]),
        )
    except (json.JSONDecodeError, KeyError, ValueError, TypeError):
        log.warning("session.unreadable")
        return None


async def end(redis: Redis, token: str | None) -> None:
    """Sign out. Safe to call with a token that was never valid."""
    if not token:
        return
    key = _key(token)
    session = await read(redis, token)
    pipe = redis.pipeline()
    pipe.delete(key)
    if session is not None:
        pipe.srem(_index(session.workspace_id), key)
    await pipe.execute()


async def end_all(redis: Redis, workspace_id: uuid.UUID) -> int:
    """Sign everyone in a workspace out. Used when its data is wiped."""
    index = _index(workspace_id)
    keys = set(await redis.smembers(index))  # type: ignore[misc]
    if not keys:
        await redis.delete(index)
        return 0
    pipe = redis.pipeline()
    pipe.delete(*keys)
    pipe.delete(index)
    await pipe.execute()
    return len(keys)


__all__ = ["Session", "end", "end_all", "read", "start"]
