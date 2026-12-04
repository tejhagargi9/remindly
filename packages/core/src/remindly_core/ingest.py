"""Storing, editing and deleting chat messages (platform-neutral).

Only messages from channels on the allow-list are stored. Every change marks
the affected conversation for re-extraction, so facts always reflect the
current messages: an edit updates them, a delete removes them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.models import Channel, Message, Platform, Thread, Workspace

# Very long messages (logs, pasted files) are cut: the start carries the meaning,
# and the rest would only eat the model's token budget.
MAX_CONTENT_CHARS = 4000


@dataclass(frozen=True)
class MessageInfo:
    """A message as the platform reports it."""

    external_id: str
    channel_external_id: str  # the allow-listed channel (a thread's parent)
    author_external_id: str
    author_name: str
    content: str
    sent_at: datetime
    platform_thread_id: str | None = None
    reply_to_external_id: str | None = None
    edited_at: datetime | None = None


@dataclass(frozen=True)
class StoredResult:
    channel_ids: set[str]  # internal ids of channels that got new messages
    stored: int


async def allowed_channel(
    session: AsyncSession, platform: Platform, workspace_external_id: str, channel_external_id: str
) -> Channel | None:
    """The channel, if Remindly may read it."""
    result = await session.execute(
        select(Channel)
        .join(Workspace, Workspace.id == Channel.workspace_id)
        .where(
            Workspace.platform == platform,
            Workspace.external_id == workspace_external_id,
            Channel.external_id == channel_external_id,
            Channel.is_allowed.is_(True),
        )
    )
    return result.scalar_one_or_none()


def _clean(content: str) -> str:
    content = content.strip()
    return content[:MAX_CONTENT_CHARS] + (" […]" if len(content) > MAX_CONTENT_CHARS else "")


async def store_messages(
    session: AsyncSession, channel: Channel, messages: Iterable[MessageInfo]
) -> int:
    """Store new messages for an allowed channel. Already-stored ones are skipped,
    so live events and backfill can overlap safely. Returns how many were new."""
    rows = [
        {
            "workspace_id": channel.workspace_id,
            "channel_id": channel.id,
            "external_id": m.external_id,
            "platform_thread_id": m.platform_thread_id,
            "reply_to_external_id": m.reply_to_external_id,
            "author_external_id": m.author_external_id,
            "author_name": m.author_name[:200],
            "content": _clean(m.content),
            "sent_at": m.sent_at,
            "edited_at": m.edited_at,
        }
        for m in messages
        if m.content.strip()
    ]
    if not rows:
        return 0
    result = await session.execute(
        insert(Message)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["channel_id", "external_id"])
        .returning(Message.id)
    )
    return len(result.all())


async def _mark_threads(session: AsyncSession, thread_ids: Iterable[object]) -> None:
    ids = [t for t in thread_ids if t is not None]
    if ids:
        await session.execute(
            update(Thread).where(Thread.id.in_(ids)).values(needs_extraction=True)
        )


async def edit_message(
    session: AsyncSession,
    workspace: Workspace,
    external_id: str,
    content: str,
    edited_at: datetime | None,
) -> Message | None:
    """A message was edited. Returns the stored message, or None if we don't have it."""
    result = await session.execute(
        select(Message).where(
            Message.workspace_id == workspace.id, Message.external_id == external_id
        )
    )
    message = result.scalar_one_or_none()
    if message is None:
        return None
    cleaned = _clean(content)
    if not cleaned:
        # Edited down to nothing (e.g. only an attachment left): treat as deleted.
        await delete_messages(session, workspace, [external_id])
        return None
    if cleaned != message.content:
        message.content = cleaned
        message.edited_at = edited_at
        await _mark_threads(session, [message.thread_id])
    return message


async def delete_messages(
    session: AsyncSession, workspace: Workspace, external_ids: Iterable[str]
) -> list[Message]:
    """Messages were deleted on the platform: delete them (their facts cascade).

    Returns the deleted rows so the caller knows which channels to reprocess.
    """
    ids = list(external_ids)
    if not ids:
        return []
    result = await session.execute(
        delete(Message)
        .where(Message.workspace_id == workspace.id, Message.external_id.in_(ids))
        .returning(Message)
    )
    deleted = list(result.scalars())
    await _mark_threads(session, {m.thread_id for m in deleted})
    return deleted


async def delete_platform_thread(
    session: AsyncSession, workspace: Workspace, platform_thread_id: str
) -> list[Message]:
    """A whole platform thread (Discord thread or forum post) was deleted."""
    result = await session.execute(
        delete(Message)
        .where(
            Message.workspace_id == workspace.id,
            Message.platform_thread_id == platform_thread_id,
        )
        .returning(Message)
    )
    deleted = list(result.scalars())
    await session.execute(
        delete(Thread).where(
            Thread.workspace_id == workspace.id, Thread.external_id == platform_thread_id
        )
    )
    return deleted
