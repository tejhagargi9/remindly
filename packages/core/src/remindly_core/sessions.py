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
from collections.abc import Sequence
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
    """Who is signed in, and which workspaces they may look at.

    Slack sign-in yields exactly one: the workspace whose Slack you used.
    Discord yields every server you're in that has Remindly, which is usually
    one and occasionally several — hence a list rather than a single id.
    `workspace_id` is the one shown unless the dashboard asks for another.
    """

    workspace_id: uuid.UUID
    platform: Platform
    external_user_id: str
    name: str
    started_at: datetime
    workspace_ids: tuple[uuid.UUID, ...] = ()

    def may_view(self, workspace_id: uuid.UUID) -> bool:
        """Switching workspaces is a URL parameter, so it has to be checked."""
        return workspace_id == self.workspace_id or workspace_id in self.workspace_ids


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
    workspace_ids: Sequence[uuid.UUID] = (),
) -> str:
    """Sign someone in. Returns the token to put in their cookie."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    key = _key(token)
    viewable = list(dict.fromkeys([workspace_id, *workspace_ids]))
    payload = json.dumps(
        {
            "w": str(workspace_id),
            "ws": [str(i) for i in viewable],
            "p": platform.value,
            "u": external_user_id,
            "n": name,
            "t": datetime.now(UTC).isoformat(),
        }
    )
    pipe = redis.pipeline()
    pipe.set(key, payload, ex=ttl_seconds)
    # Indexed under every workspace it can see, so wiping any one of them
    # ends this session too.
    for one in viewable:
        pipe.sadd(_index(one), key)
        # The index outlives any one session, but not for ever.
        pipe.expire(_index(one), ttl_seconds * 2)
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
        # Sessions written before switching existed carry no "ws".
        viewable = tuple(uuid.UUID(i) for i in data.get("ws") or [data["w"]])
        return Session(
            workspace_id=uuid.UUID(data["w"]),
            platform=Platform(data["p"]),
            external_user_id=str(data["u"]),
            name=str(data.get("n") or ""),
            started_at=datetime.fromisoformat(data["t"]),
            workspace_ids=viewable,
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
        for one in session.workspace_ids or (session.workspace_id,):
            pipe.srem(_index(one), key)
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
