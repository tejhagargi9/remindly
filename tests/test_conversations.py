"""Grouping messages into conversations (remindly_core.conversations)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.conversations import Conv, Msg, delete_empty_threads, group, group_channel
from remindly_core.ingest import MessageInfo, delete_messages, store_messages
from remindly_core.models import Channel, Message, Platform, Thread
from remindly_core.workspaces import ChannelInfo, record_install, set_allowed_channels

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
GAP = timedelta(minutes=30)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def run(messages: list[Msg], **kw: object) -> dict[object, Conv]:
    result = group(
        messages,
        kw.get("channel_convs", []),  # type: ignore[arg-type]
        kw.get("platform_convs", {}),  # type: ignore[arg-type]
        kw.get("known", {}),  # type: ignore[arg-type]
        gap=GAP,
        max_size=kw.get("max_size", 50),  # type: ignore[arg-type]
    )
    return result.assignments


def test_messages_close_in_time_share_a_conversation() -> None:
    a = run([Msg(1, "1", at(0)), Msg(2, "2", at(10)), Msg(3, "3", at(35))])
    assert a[1] is a[2] is a[3]


def test_a_long_silence_starts_a_new_conversation() -> None:
    a = run([Msg(1, "1", at(0)), Msg(2, "2", at(31))])
    assert a[1] is not a[2]


def test_a_reply_joins_its_target_even_after_a_gap() -> None:
    a = run(
        [Msg(1, "1", at(0)), Msg(2, "2", at(5)), Msg(3, "3", at(240), reply_to_external_id="1")]
    )
    assert a[3] is a[1]


def test_platform_threads_are_their_own_conversation() -> None:
    a = run(
        [
            Msg(1, "1", at(0)),
            Msg(2, "2", at(1), platform_thread_id="t1"),
            Msg(3, "3", at(2), platform_thread_id="t1"),
        ]
    )
    assert a[2] is a[3] and a[2] is not a[1]
    assert a[2].external_id == "t1"


def test_full_conversations_overflow_into_a_new_one() -> None:
    a = run([Msg(i, str(i), at(i)) for i in range(5)], max_size=3)
    assert a[0] is a[2] and a[3] is not a[2]


def test_out_of_order_messages_join_an_existing_conversation() -> None:
    existing = Conv(at(10), at(20), size=4)
    a = run([Msg(1, "1", at(-15))], channel_convs=[existing])  # within the gap before it
    assert a[1] is existing
    assert existing.started_at == at(-15)


# --- With the database --------------------------------------------------------


async def _allowed_channel(session: AsyncSession) -> Channel:
    ws = await record_install(
        session,
        platform=Platform.DISCORD,
        external_id="g1",
        name="Acme",
        channels=[ChannelInfo("c1", "payments")],
    )
    change = await set_allowed_channels(session, ws, ["c1"])
    return change.allowed[0]


def info(ext: str, minutes: float, **kw: str) -> MessageInfo:
    return MessageInfo(
        external_id=ext,
        channel_external_id="c1",
        author_external_id="u1",
        author_name="Dana",
        content=f"message {ext}",
        sent_at=at(minutes),
        **kw,  # type: ignore[arg-type]
    )


@pytest.mark.integration
async def test_group_channel_stores_threads_and_is_incremental(session: AsyncSession) -> None:
    channel = await _allowed_channel(session)
    await store_messages(session, channel, [info("1", 0), info("2", 5), info("3", 120)])
    changed, more = await group_channel(session, channel, gap=GAP, max_size=50)
    assert len(changed) == 2 and not more

    # A late reply to message 1 joins that conversation, not a new one.
    await store_messages(session, channel, [info("4", 300, reply_to_external_id="1")])
    changed, _ = await group_channel(session, channel, gap=GAP, max_size=50)
    rows = {m.external_id: m.thread_id for m in (await session.execute(select(Message))).scalars()}
    assert rows["4"] == rows["1"] != rows["3"]
    assert changed == {rows["1"]}
    thread = await session.get(Thread, rows["1"])
    assert thread is not None and thread.needs_extraction
    assert thread.last_message_at == at(300)


@pytest.mark.integration
async def test_threads_left_empty_by_deletes_are_removed(session: AsyncSession) -> None:
    channel = await _allowed_channel(session)
    await store_messages(session, channel, [info("1", 0)])
    await group_channel(session, channel, gap=GAP, max_size=50)
    workspace_id = channel.workspace_id
    from remindly_core.models import Workspace

    ws = await session.get(Workspace, workspace_id)
    assert ws is not None
    await delete_messages(session, ws, ["1"])
    assert await delete_empty_threads(session, channel) == 1
