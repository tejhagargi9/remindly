"""Worker jobs that drive the memory pipeline (remindly_worker.main)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from arq import Retry
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_core import jobs, llm
from remindly_core.config import Settings
from remindly_core.ingest import MessageInfo, store_messages
from remindly_core.models import Message, Platform
from remindly_core.workspaces import ChannelInfo, record_install, set_allowed_channels
from remindly_worker import main as worker

pytestmark = pytest.mark.integration


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> None:
        self.jobs.append((function, args, kwargs))


async def _channel_with_messages(
    sessionmaker: async_sessionmaker[AsyncSession], sent: list[datetime]
) -> str:
    async with sessionmaker() as session:
        ws = await record_install(
            session,
            platform=Platform.DISCORD,
            external_id="g1",
            name="Acme",
            channels=[ChannelInfo("c1", "launch")],
        )
        channel = (await set_allowed_channels(session, ws, ["c1"])).allowed[0]
        await store_messages(
            session,
            channel,
            [MessageInfo(str(i), "c1", "u1", "Dana", "hello", t) for i, t in enumerate(sent)],
        )
        await session.commit()
        return str(channel.id)


def ctx(sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> dict[str, Any]:
    return {"sessionmaker": sessionmaker, "settings": settings, "redis": FakeQueue()}


async def test_quiet_conversations_are_queued_for_extraction(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    now = datetime.now(UTC)
    channel_id = await _channel_with_messages(
        sessionmaker, [now - timedelta(days=2), now - timedelta(seconds=5)]
    )
    c = ctx(sessionmaker, settings)

    result = await worker.process_channel(c, channel_id)

    assert result == {"threads": 2, "queued": 1}
    names = [name for name, _, _ in c["redis"].jobs]
    # The old conversation is extracted now; the active one is looked at again later.
    assert names == [jobs.EXTRACT_THREAD, jobs.PROCESS_CHANNEL]
    assert c["redis"].jobs[1][2]["_defer_by"] > 100
    async with sessionmaker() as session:
        assert all(m.thread_id for m in (await session.execute(select(Message))).scalars())


async def test_channels_off_the_allow_list_are_ignored(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    import uuid

    assert await worker.process_channel(ctx(sessionmaker, settings), str(uuid.uuid4())) == {
        "threads": 0,
        "queued": 0,
    }


async def test_sweep_finds_channels_with_outstanding_work(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    channel_id = await _channel_with_messages(sessionmaker, [datetime.now(UTC)])
    c = ctx(sessionmaker, settings)
    assert await worker.sweep(c) == 1
    assert c["redis"].jobs[0][1] == (channel_id,)


async def test_rate_limits_become_a_delayed_retry(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def limited(*_: Any, **__: Any) -> Any:
        raise llm.LLMRateLimited("slow down", retry_after=42)

    monkeypatch.setattr(worker, "process_thread", limited)
    with pytest.raises(Retry) as info:
        await worker.extract_thread(
            ctx(sessionmaker, settings), "00000000-0000-0000-0000-000000000000"
        )
    assert info.value.defer_score == 43_000
