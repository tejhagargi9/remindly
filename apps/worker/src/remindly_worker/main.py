"""arq worker: the memory pipeline.

Run with: arq remindly_worker.main.WorkerSettings

Jobs:
- process_channel: group a channel's new messages into conversations, then queue
  extraction for conversations that have gone quiet.
- extract_thread: extract, embed and supersede facts for one conversation.
- sweep (every 5 min): re-queue anything missed (e.g. while a job was running).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from arq import Retry
from arq.connections import RedisSettings
from arq.cron import cron
from arq.worker import func
from sqlalchemy import exists, or_, select

from remindly_core import db, jobs
from remindly_core.config import get_settings
from remindly_core.conversations import delete_empty_threads, group_channel
from remindly_core.db import session_scope
from remindly_core.llm import LLMError, LLMRateLimited
from remindly_core.memory import process_thread
from remindly_core.models import Channel, Message, Thread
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


async def process_channel(ctx: dict[str, Any], channel_id: str) -> dict[str, int]:
    settings = ctx["settings"]
    sessionmaker = ctx["sessionmaker"]
    cid = uuid.UUID(channel_id)
    gap = timedelta(minutes=settings.thread_gap_minutes)
    grouped_threads: set[uuid.UUID] = set()

    more = True
    while more:
        async with session_scope(sessionmaker) as session:
            channel = await session.get(Channel, cid)
            if channel is None or not channel.is_allowed:
                return {"threads": 0, "queued": 0}
            changed, more = await group_channel(
                session, channel, gap=gap, max_size=settings.thread_max_messages
            )
            grouped_threads |= changed

    async with session_scope(sessionmaker) as session:
        channel = await session.get(Channel, cid)
        if channel is None:
            return {"threads": len(grouped_threads), "queued": 0}
        await delete_empty_threads(session, channel)
        pending = list(
            (
                await session.execute(
                    select(Thread.id, Thread.last_message_at).where(
                        Thread.channel_id == cid, Thread.needs_extraction.is_(True)
                    )
                )
            ).all()
        )

    now = datetime.now(UTC)
    quiet = timedelta(seconds=settings.extraction_quiet_seconds)
    queued = 0
    next_due: datetime | None = None
    for thread_id, last_message_at in pending:
        due = last_message_at + quiet
        if due <= now:
            await jobs.enqueue_extract_thread(ctx["redis"], thread_id)
            queued += 1
        else:
            next_due = due if next_due is None else min(next_due, due)
    if next_due is not None:
        # Some conversations are still active: look again once they've gone quiet.
        await jobs.enqueue_process_channel(
            ctx["redis"], cid, defer_seconds=(next_due - now).total_seconds() + 1
        )
    log.info(
        "worker.channel_processed",
        channel_id=channel_id,
        threads=len(grouped_threads),
        queued=queued,
    )
    return {"threads": len(grouped_threads), "queued": queued}


async def extract_thread(ctx: dict[str, Any], thread_id: str) -> dict[str, int]:
    try:
        result = await process_thread(ctx["sessionmaker"], ctx["settings"], uuid.UUID(thread_id))
    except LLMRateLimited as exc:
        log.info("worker.rate_limited", thread_id=thread_id, retry_after=exc.retry_after)
        raise Retry(defer=exc.retry_after + 1) from exc
    except LLMError as exc:
        # Usually transient (provider hiccup, bad JSON). arq retries with backoff.
        log.warning("worker.extract_failed", thread_id=thread_id, error=str(exc))
        raise Retry(defer=30 * ctx.get("job_try", 1)) from exc
    return {"facts": result.facts, "superseded": result.superseded}


async def sweep(ctx: dict[str, Any]) -> int:
    """Queue processing for every allowed channel with outstanding work."""
    async with ctx["sessionmaker"]() as session:
        channel_ids = list(
            (
                await session.execute(
                    select(Channel.id).where(
                        Channel.is_allowed.is_(True),
                        or_(
                            exists().where(
                                Message.channel_id == Channel.id, Message.thread_id.is_(None)
                            ),
                            exists().where(
                                Thread.channel_id == Channel.id,
                                Thread.needs_extraction.is_(True),
                            ),
                        ),
                    )
                )
            ).scalars()
        )
    for cid in channel_ids:
        await jobs.enqueue_process_channel(ctx["redis"], cid, defer_seconds=0)
    return len(channel_ids)


async def heartbeat(ctx: dict[str, Any]) -> str:
    """Proves the worker is processing jobs and can reach the database."""
    await db.ping(ctx["engine"])
    return "ok"


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        func(process_channel, name=jobs.PROCESS_CHANNEL, max_tries=5, timeout=600),
        # LLM calls are paced (and may wait for the rate limit), so allow time and retries.
        func(extract_thread, name=jobs.EXTRACT_THREAD, max_tries=20, timeout=1800),
        heartbeat,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(sweep, minute=set(range(0, 60, 5)), run_at_startup=True),
        cron(heartbeat, minute={0, 30}),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    # Mostly waiting on one LLM call at a time; a few slots keep grouping moving meanwhile.
    max_jobs = 4
    # Don't keep results: lets the same job id be queued again as soon as it finishes.
    keep_result = 0
