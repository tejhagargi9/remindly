"""arq worker. Phase 0: connects to Postgres and runs a heartbeat job.

Run with: arq remindly_worker.main.WorkerSettings
Jobs added in Phase 1: backfill, threading, fact extraction, embeddings, supersede.
"""

from __future__ import annotations

from typing import Any, ClassVar

from arq.connections import RedisSettings
from arq.cron import cron

from remindly_core import db
from remindly_core.config import get_settings
from remindly_core.observability import configure_observability, get_logger

log = get_logger(__name__)


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_observability(settings, service="worker")
    ctx["settings"] = settings
    ctx["engine"] = db.create_engine(settings)
    ctx["sessionmaker"] = db.create_sessionmaker(ctx["engine"])
    await db.ping(ctx["engine"])
    log.info("worker.started", environment=settings.environment)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["engine"].dispose()


async def heartbeat(ctx: dict[str, Any]) -> str:
    """Proves the worker is processing jobs and can reach the database."""
    await db.ping(ctx["engine"])
    log.info("worker.heartbeat")
    return "ok"


class WorkerSettings:
    functions: ClassVar[list[Any]] = [heartbeat]
    cron_jobs: ClassVar[list[Any]] = [cron(heartbeat, minute={0, 15, 30, 45}, run_at_startup=True)]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 10
    job_timeout = 300
