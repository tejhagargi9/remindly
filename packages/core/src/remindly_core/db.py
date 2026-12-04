"""Async database engine and sessions (SQLAlchemy 2 + asyncpg)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from remindly_core.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        # asyncpg connect timeout in seconds: fail fast when Postgres is unreachable.
        connect_args={"timeout": 5},
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session_scope(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """A session that commits on success and rolls back on error."""
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


PING_TIMEOUT_SECONDS = 2.0


async def ping(engine: AsyncEngine) -> None:
    """Raise if the database can't be reached within PING_TIMEOUT_SECONDS."""
    async with asyncio.timeout(PING_TIMEOUT_SECONDS), engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
