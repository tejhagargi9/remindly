"""Shared fixtures.

Unit tests need nothing running. Tests marked `integration` need Postgres and
Redis from docker compose; they run against a separate `remindly_test`
database, built fresh with the real migrations, and are skipped if Postgres
isn't reachable.
"""

from __future__ import annotations

import os

# Before anything imports LiteLLM (test modules may import it directly):
# stop it loading the developer's real .env into the test environment.
os.environ["LITELLM_MODE"] = "PRODUCTION"

import asyncio
from collections.abc import AsyncIterator, Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from remindly_core.config import Settings, get_settings

BASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+asyncpg://remindly:remindly@127.0.0.1:5432/remindly"
)
TEST_DB = "remindly_test"
TEST_URL = make_url(BASE_URL).set(database=TEST_DB).render_as_string(hide_password=False)


@pytest.fixture(autouse=True)
def _fresh_llm_budget() -> Iterator[None]:
    """Each test starts with an unspent LLM token budget (no real waiting)."""
    from remindly_core import llm

    llm._budgets.clear()
    yield
    llm._budgets.clear()


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="test", _env_file=None)


async def _recreate_test_database() -> None:
    admin = create_async_engine(BASE_URL, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)'))
            await conn.execute(text(f'CREATE DATABASE "{TEST_DB}"'))
    finally:
        await admin.dispose()


def _migrate_test_database() -> None:
    from alembic import command
    from alembic.config import Config

    os.environ["DATABASE_URL"] = TEST_URL
    get_settings.cache_clear()
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        command.upgrade(Config(os.path.join(root, "infra", "alembic.ini")), "head")
    finally:
        os.environ["DATABASE_URL"] = BASE_URL
        get_settings.cache_clear()


@pytest.fixture(scope="session")
def migrated_db() -> Iterator[str]:
    try:
        asyncio.run(_recreate_test_database())
    except (OSError, ConnectionError) as exc:
        pytest.skip(f"Postgres not reachable ({exc}); start it with docker compose")
    _migrate_test_database()
    yield TEST_URL


@pytest.fixture
async def engine(migrated_db: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(migrated_db)
    yield eng
    await eng.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session whose work is rolled back after each test."""
    async with engine.connect() as conn:
        trans = await conn.begin()
        factory = async_sessionmaker(bind=conn, expire_on_commit=False)
        async with factory() as s:
            yield s
        await trans.rollback()


@pytest.fixture
async def sessionmaker(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """For code that opens its own sessions and commits: commits become savepoints
    inside one outer transaction that is rolled back after the test."""
    async with engine.connect() as conn:
        trans = await conn.begin()
        yield async_sessionmaker(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        await trans.rollback()
