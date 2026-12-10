"""Redis client helpers (the queue for arq lives on the same Redis)."""

from __future__ import annotations

import asyncio

from redis.asyncio import Redis

from remindly_core.config import Settings


def create_redis(settings: Settings) -> Redis:
    client: Redis = Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        # Fail fast instead of hanging when Redis is unreachable.
        socket_connect_timeout=2,
        socket_timeout=5,
    )
    return client


PING_TIMEOUT_SECONDS = 2.0


async def ping(client: Redis) -> None:
    """Raise if Redis can't be reached within PING_TIMEOUT_SECONDS."""
    async with asyncio.timeout(PING_TIMEOUT_SECONDS):
        await client.ping()
