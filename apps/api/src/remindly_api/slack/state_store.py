"""The OAuth state store, backed by Redis.

The `state` parameter is what stops someone from handing a victim a crafted
install link and having the result land in their own workspace (CSRF). It must
be single-use and short-lived, and it has to work across however many API
processes are running, which rules out Bolt's default on-disk store.
"""

from __future__ import annotations

import logging
import secrets

from redis.asyncio import Redis
from slack_sdk.oauth.state_store.async_state_store import AsyncOAuthStateStore

KEY_PREFIX = "slack:oauth:state:"


class RedisOAuthStateStore(AsyncOAuthStateStore):
    def __init__(self, redis: Redis, *, expiration_seconds: int = 600) -> None:
        self._redis = redis
        self._expiration_seconds = expiration_seconds

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(__name__)

    async def async_issue(self, *args: object, **kwargs: object) -> str:
        state = secrets.token_urlsafe(32)
        await self._redis.set(KEY_PREFIX + state, "1", ex=self._expiration_seconds)
        return state

    async def async_consume(self, state: str) -> bool:
        """True exactly once per issued state: DEL reports whether it removed a key."""
        if not state:
            return False
        removed = await self._redis.delete(KEY_PREFIX + state)
        return bool(removed)
