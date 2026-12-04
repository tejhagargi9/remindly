"""Grouping stored messages into conversations (the `threads` table).

Facts are extracted per conversation, so the grouping decides what context the
model sees. Rules, in order:

1. A message inside a platform thread (Discord thread / forum post) belongs to
   that thread's conversation.
2. A reply joins the conversation of the message it replies to.
3. Otherwise it joins the channel conversation whose time span it falls within,
   allowing a gap of THREAD_GAP_MINUTES, unless that conversation is full
   (THREAD_MAX_MESSAGES); else it starts a new one.

Messages may arrive out of order (backfill reads newest first, live events
arrive in real time), so rule 3 looks on both sides of a conversation's span.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, and_, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.models import Channel, Message, Thread

# Messages grouped per run, so one huge backfill can't hold a transaction open for long.
BATCH_SIZE = 2000


@dataclass
class Conv:
    """A conversation being built: an existing thread row or a new one."""

    started_at: datetime
    last_message_at: datetime
    size: int = 0
    external_id: str | None = None
    thread_id: uuid.UUID | None = None  # None until saved
    touched: bool = False

    def covers(self, when: datetime, gap: timedelta) -> bool:
        return self.started_at - gap <= when <= self.last_message_at + gap

    def add(self, when: datetime) -> None:
        self.started_at = min(self.started_at, when)
        self.last_message_at = max(self.last_message_at, when)
        self.size += 1
        self.touched = True


@dataclass
class Msg:
    key: object  # caller's id for the message
    external_id: str
    sent_at: datetime
    platform_thread_id: str | None = None
    reply_to_external_id: str | None = None


@dataclass
class Grouping:
    assignments: dict[object, Conv] = field(default_factory=dict)
    new: list[Conv] = field(default_factory=list)


def group(
    messages: list[Msg],
    channel_convs: list[Conv],
    platform_convs: dict[str, Conv],
    known_external: dict[str, Conv],
    *,
    gap: timedelta,
    max_size: int,
) -> Grouping:
    """Assign each message to a conversation. Pure: mutates only the Conv objects.

    channel_convs: existing channel conversations near these messages.
    platform_convs: existing conversations for platform threads, by thread id.
    known_external: conversation of already-grouped messages, by message external id
        (reply targets).
    """
    result = Grouping()
    by_external = dict(known_external)
    convs = list(channel_convs)

    for m in sorted(messages, key=lambda m: m.sent_at):
        conv: Conv | None = None
        if m.platform_thread_id:
            conv = platform_convs.get(m.platform_thread_id)
            if conv is None:
                conv = Conv(m.sent_at, m.sent_at, external_id=m.platform_thread_id)
                platform_convs[m.platform_thread_id] = conv
                result.new.append(conv)
        elif m.reply_to_external_id and m.reply_to_external_id in by_external:
            conv = by_external[m.reply_to_external_id]
        else:
            gap_candidates = [c for c in convs if c.size < max_size and c.covers(m.sent_at, gap)]
            if gap_candidates:
                conv = min(
                    gap_candidates,
                    key=lambda c: min(
                        abs(c.last_message_at - m.sent_at), abs(c.started_at - m.sent_at)
                    ),
                )
            else:
                conv = Conv(m.sent_at, m.sent_at)
                convs.append(conv)
                result.new.append(conv)

        conv.add(m.sent_at)
        result.assignments[m.key] = conv
        by_external[m.external_id] = conv
    return result


async def group_channel(
    session: AsyncSession, channel: Channel, *, gap: timedelta, max_size: int
) -> tuple[set[uuid.UUID], bool]:
    """Group a batch of the channel's ungrouped messages.

    Returns (thread ids that changed, whether more ungrouped messages remain).
    """
    pending = list(
        (
            await session.execute(
                select(Message)
                .where(Message.channel_id == channel.id, Message.thread_id.is_(None))
                .order_by(Message.sent_at)
                .limit(BATCH_SIZE + 1)
            )
        ).scalars()
    )
    more = len(pending) > BATCH_SIZE
    pending = pending[:BATCH_SIZE]
    if not pending:
        return set(), False

    lo = pending[0].sent_at - gap
    hi = pending[-1].sent_at + gap
    platform_ids = {m.platform_thread_id for m in pending if m.platform_thread_id}
    reply_ids = {m.reply_to_external_id for m in pending if m.reply_to_external_id}

    sizes = (
        select(Message.thread_id, func.count().label("n"))
        .where(Message.channel_id == channel.id, Message.thread_id.is_not(None))
        .group_by(Message.thread_id)
        .subquery()
    )
    conditions: list[ColumnElement[bool]] = [
        and_(Thread.external_id.is_(None), Thread.last_message_at >= lo, Thread.started_at <= hi)
    ]
    if platform_ids:
        conditions.append(Thread.external_id.in_(platform_ids))
    if reply_ids:
        conditions.append(
            Thread.id.in_(
                select(Message.thread_id).where(
                    Message.channel_id == channel.id, Message.external_id.in_(reply_ids)
                )
            )
        )
    candidate_filter = or_(*conditions)
    rows = (
        await session.execute(
            select(Thread, func.coalesce(sizes.c.n, 0))
            .outerjoin(sizes, sizes.c.thread_id == Thread.id)
            .where(Thread.channel_id == channel.id, candidate_filter)
        )
    ).all()

    convs_by_id: dict[uuid.UUID, Conv] = {}
    channel_convs: list[Conv] = []
    platform_convs: dict[str, Conv] = {}
    for thread, size in rows:
        conv = Conv(
            thread.started_at,
            thread.last_message_at,
            size=size,
            external_id=thread.external_id,
            thread_id=thread.id,
        )
        convs_by_id[thread.id] = conv
        if thread.external_id:
            platform_convs[thread.external_id] = conv
        else:
            channel_convs.append(conv)

    known_external: dict[str, Conv] = {}
    if reply_ids:
        for ext_id, thread_id in (
            await session.execute(
                select(Message.external_id, Message.thread_id).where(
                    Message.channel_id == channel.id,
                    Message.external_id.in_(reply_ids),
                    Message.thread_id.is_not(None),
                )
            )
        ).all():
            if thread_id in convs_by_id:
                known_external[ext_id] = convs_by_id[thread_id]

    grouping = group(
        [
            Msg(m.id, m.external_id, m.sent_at, m.platform_thread_id, m.reply_to_external_id)
            for m in pending
        ],
        channel_convs,
        platform_convs,
        known_external,
        gap=gap,
        max_size=max_size,
    )

    threads_by_id = {t.id: t for t, _ in rows}
    for conv in grouping.new:
        thread = Thread(
            workspace_id=channel.workspace_id,
            channel_id=channel.id,
            external_id=conv.external_id,
            started_at=conv.started_at,
            last_message_at=conv.last_message_at,
            needs_extraction=True,
        )
        session.add(thread)
        await session.flush()
        conv.thread_id = thread.id
        threads_by_id[thread.id] = thread

    changed: set[uuid.UUID] = set()
    for conv in {id(c): c for c in grouping.assignments.values()}.values():
        assert conv.thread_id is not None
        thread = threads_by_id[conv.thread_id]
        thread.started_at = conv.started_at
        thread.last_message_at = conv.last_message_at
        thread.needs_extraction = True
        changed.add(conv.thread_id)

    for message in pending:
        conv = grouping.assignments[message.id]
        message.thread_id = conv.thread_id

    await session.flush()
    return changed, more


async def delete_empty_threads(session: AsyncSession, channel: Channel) -> int:
    """Conversations whose messages were all deleted."""
    empty = select(Thread.id).where(
        Thread.channel_id == channel.id,
        ~exists().where(Message.thread_id == Thread.id),
    )
    ids = list((await session.execute(empty)).scalars())
    if ids:
        await session.execute(delete(Thread).where(Thread.id.in_(ids)))
    return len(ids)
