"""Storing, editing and deleting messages (remindly_core.ingest)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.ingest import (
    MAX_CONTENT_CHARS,
    MessageInfo,
    allowed_channel,
    delete_messages,
    delete_platform_thread,
    edit_message,
    store_messages,
)
from remindly_core.models import Message, Platform, Thread, Workspace
from remindly_core.workspaces import ChannelInfo, record_install, set_allowed_channels

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def info(ext: str, content: str = "hello", **kw: object) -> MessageInfo:
    return MessageInfo(
        external_id=ext,
        channel_external_id="c1",
        author_external_id="u1",
        author_name="Dana",
        content=content,
        sent_at=NOW,
        **kw,  # type: ignore[arg-type]
    )


async def _setup(session: AsyncSession) -> Workspace:
    ws = await record_install(
        session,
        platform=Platform.DISCORD,
        external_id="g1",
        name="Acme",
        channels=[ChannelInfo("c1", "payments"), ChannelInfo("c2", "random")],
    )
    await set_allowed_channels(session, ws, ["c1"])
    return ws


async def _count(session: AsyncSession) -> int:
    return (await session.execute(select(func.count()).select_from(Message))).scalar_one()


async def test_only_allowed_channels_are_readable(session: AsyncSession) -> None:
    await _setup(session)
    assert await allowed_channel(session, Platform.DISCORD, "g1", "c1") is not None
    assert await allowed_channel(session, Platform.DISCORD, "g1", "c2") is None
    assert await allowed_channel(session, Platform.DISCORD, "other", "c1") is None


async def test_store_skips_duplicates_and_empty_messages(session: AsyncSession) -> None:
    await _setup(session)
    channel = await allowed_channel(session, Platform.DISCORD, "g1", "c1")
    assert channel is not None
    assert await store_messages(session, channel, [info("1"), info("2"), info("3", "   ")]) == 2
    assert await store_messages(session, channel, [info("1"), info("4")]) == 1
    assert await _count(session) == 3


async def test_long_messages_are_cut(session: AsyncSession) -> None:
    await _setup(session)
    channel = await allowed_channel(session, Platform.DISCORD, "g1", "c1")
    assert channel is not None
    await store_messages(session, channel, [info("1", "x" * (MAX_CONTENT_CHARS + 500))])
    stored = (await session.execute(select(Message))).scalar_one()
    assert len(stored.content) < MAX_CONTENT_CHARS + 10


async def _with_thread(session: AsyncSession, ws: Workspace) -> Thread:
    channel = await allowed_channel(session, Platform.DISCORD, "g1", "c1")
    assert channel is not None
    await store_messages(session, channel, [info("1"), info("2", platform_thread_id="t1")])
    thread = Thread(
        workspace_id=ws.id,
        channel_id=channel.id,
        started_at=NOW,
        last_message_at=NOW,
        needs_extraction=False,
    )
    session.add(thread)
    await session.flush()
    for m in (await session.execute(select(Message))).scalars():
        m.thread_id = thread.id
    await session.flush()
    return thread


async def test_edits_update_content_and_mark_for_reextraction(session: AsyncSession) -> None:
    ws = await _setup(session)
    thread = await _with_thread(session, ws)
    edited = await edit_message(session, ws, "1", "launch is the 18th", NOW)
    assert edited is not None and edited.content == "launch is the 18th"
    await session.refresh(thread)
    assert thread.needs_extraction
    assert await edit_message(session, ws, "unknown", "x", NOW) is None


async def test_editing_to_nothing_deletes(session: AsyncSession) -> None:
    ws = await _setup(session)
    await _with_thread(session, ws)
    assert await edit_message(session, ws, "1", "  ", NOW) is None
    assert await _count(session) == 1


async def test_deletes_remove_messages_and_mark_threads(session: AsyncSession) -> None:
    ws = await _setup(session)
    thread = await _with_thread(session, ws)
    deleted = await delete_messages(session, ws, ["1", "missing"])
    assert [m.external_id for m in deleted] == ["1"]
    await session.refresh(thread)
    assert thread.needs_extraction


async def test_deleting_a_platform_thread(session: AsyncSession) -> None:
    ws = await _setup(session)
    await _with_thread(session, ws)
    deleted = await delete_platform_thread(session, ws, "t1")
    assert [m.external_id for m in deleted] == ["2"]
    assert await _count(session) == 1
