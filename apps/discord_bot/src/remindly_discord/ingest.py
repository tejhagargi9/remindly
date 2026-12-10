"""Reading Discord messages into memory: live events and history backfill.

Only channels on the allow-list are read. A message inside a thread or forum
post counts as part of its parent channel. Bot and system messages are skipped.

Backfill runs when a channel is allowed and resumes after a restart:
- First pass: newest to oldest, back BACKFILL_DAYS or BACKFILL_MAX_MESSAGES_PER_CHANNEL,
  saving progress (Channel.backfill_cursor) after every page; then threads.
- After that, each start-up only fetches what's newer than the last stored message.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord
from sqlalchemy import BigInteger, cast, func, select

from remindly_core import jobs
from remindly_core.db import session_scope
from remindly_core.ingest import MessageInfo, allowed_channel, store_messages
from remindly_core.models import Channel, Message, Platform
from remindly_core.observability import get_logger

if TYPE_CHECKING:
    from remindly_discord.bot import RemindlyBot

log = get_logger(__name__)

STORED_TYPES = (discord.MessageType.default, discord.MessageType.reply)
PAGE_SIZE = 100


def parent_channel_id(channel: object) -> int | None:
    """The allow-listed channel a message belongs to (a thread's parent)."""
    if isinstance(channel, discord.Thread):
        return channel.parent_id
    return getattr(channel, "id", None)


def message_info(message: discord.Message) -> MessageInfo | None:
    """The neutral shape of a Discord message, or None if it isn't worth storing."""
    if message.author.bot or message.type not in STORED_TYPES or message.guild is None:
        return None
    content = message.clean_content.strip()
    if not content:
        return None
    channel = message.channel
    parent_id = parent_channel_id(channel)
    if parent_id is None:
        return None
    reply_to = message.reference.message_id if message.reference else None
    return MessageInfo(
        external_id=str(message.id),
        channel_external_id=str(parent_id),
        author_external_id=str(message.author.id),
        author_name=message.author.display_name,
        content=content,
        sent_at=message.created_at,
        platform_thread_id=str(channel.id) if isinstance(channel, discord.Thread) else None,
        reply_to_external_id=str(reply_to) if reply_to else None,
        edited_at=message.edited_at,
    )


async def store_page(
    bot: RemindlyBot, guild_id: int, channel_external_id: str, messages: list[discord.Message]
) -> tuple[uuid.UUID | None, int]:
    """Store messages for one allowed channel. Returns (channel id, newly stored)."""
    infos = [i for i in (message_info(m) for m in messages) if i is not None]
    return await store_infos(bot, guild_id, channel_external_id, infos)


async def store_infos(
    bot: RemindlyBot, guild_id: int, channel_external_id: str, infos: list[MessageInfo]
) -> tuple[uuid.UUID | None, int]:
    """Store already-converted messages (e.g. one Remindly posted for a user)."""
    async with session_scope(bot.sessionmaker) as session:
        channel = await allowed_channel(
            session, Platform.DISCORD, str(guild_id), channel_external_id
        )
        if channel is None:
            return None, 0
        stored = await store_messages(session, channel, infos) if infos else 0
        return channel.id, stored


class Backfiller:
    """Runs at most one history sync per channel at a time."""

    def __init__(self, bot: RemindlyBot) -> None:
        self.bot = bot
        self._running: dict[str, asyncio.Task[None]] = {}

    def start(self, guild: discord.Guild, channel_external_id: str) -> None:
        if channel_external_id in self._running:
            return
        task = asyncio.create_task(self._run(guild, channel_external_id))
        self._running[channel_external_id] = task
        task.add_done_callback(lambda _: self._running.pop(channel_external_id, None))

    async def wait(self) -> None:
        """For tests and shutdown."""
        while self._running:
            await asyncio.gather(*list(self._running.values()), return_exceptions=True)

    async def _run(self, guild: discord.Guild, channel_external_id: str) -> None:
        try:
            await sync_channel(self.bot, guild, channel_external_id)
        except discord.Forbidden:
            log.info("discord.backfill_no_access", channel_id=channel_external_id)
        except Exception:
            log.exception("discord.backfill_failed", channel_id=channel_external_id)


async def _channel_state(
    bot: RemindlyBot, guild_id: int, channel_external_id: str
) -> Channel | None:
    async with bot.sessionmaker() as session:
        return await allowed_channel(session, Platform.DISCORD, str(guild_id), channel_external_id)


async def _newest_stored(
    bot: RemindlyBot, channel_id: uuid.UUID, thread_id: str | None
) -> int | None:
    async with bot.sessionmaker() as session:
        condition = (
            Message.platform_thread_id == thread_id
            if thread_id
            else Message.platform_thread_id.is_(None)
        )
        # Snowflakes grow with time; compare numerically (they're stored as text).
        value = (
            await session.execute(
                select(func.max(cast(Message.external_id, BigInteger))).where(
                    Message.channel_id == channel_id, condition
                )
            )
        ).scalar_one_or_none()
        return int(value) if value is not None else None


async def _pages(history: AsyncIterator[discord.Message]) -> AsyncIterator[list[discord.Message]]:
    page: list[discord.Message] = []
    async for message in history:
        page.append(message)
        if len(page) >= PAGE_SIZE:
            yield page
            page = []
    if page:
        yield page


async def _threads(
    source: discord.TextChannel | discord.ForumChannel, cutoff: datetime
) -> list[discord.Thread]:
    threads = {t.id: t for t in source.threads}  # active threads (from the gateway cache)
    try:
        async for thread in source.archived_threads(limit=None):
            if (thread.archive_timestamp or cutoff) < cutoff:
                break
            threads[thread.id] = thread
    except discord.Forbidden:
        pass
    return list(threads.values())


async def sync_channel(bot: RemindlyBot, guild: discord.Guild, channel_external_id: str) -> None:
    settings = bot.settings
    source = guild.get_channel(int(channel_external_id))
    if not isinstance(source, discord.TextChannel | discord.ForumChannel):
        return
    state = await _channel_state(bot, guild.id, channel_external_id)
    if state is None:
        return
    channel_id = state.id
    first_pass = state.backfill_completed_at is None
    cutoff = datetime.now(UTC) - timedelta(days=settings.backfill_days)
    total = 0
    limit = settings.backfill_max_messages_per_channel

    async def save(page: list[discord.Message]) -> bool:
        nonlocal total
        cid, stored = await store_page(bot, guild.id, channel_external_id, page)
        if cid is None:
            return False  # removed from the allow-list meanwhile: stop
        total += stored
        if stored:
            await jobs.enqueue_process_channel(bot.queue, cid)
        return True

    # 1. The channel's own messages (forums have none: everything is in posts).
    if isinstance(source, discord.TextChannel):
        if first_pass:
            before = discord.Object(int(state.backfill_cursor)) if state.backfill_cursor else None
            history = source.history(
                limit=limit or None, before=before, after=cutoff, oldest_first=False
            )
            async for page in _pages(history):
                if not await save(page):
                    return
                async with session_scope(bot.sessionmaker) as session:
                    row = await session.get(Channel, channel_id)
                    if row is None:
                        return
                    row.backfill_cursor = str(min(m.id for m in page))
        else:
            newest = await _newest_stored(bot, channel_id, None)
            after = discord.Object(newest) if newest else cutoff
            async for page in _pages(
                source.history(limit=limit or None, after=after, oldest_first=True)
            ):
                if not await save(page):
                    return

    # 2. Threads and forum posts.
    for thread in await _threads(source, cutoff):
        newest = None if first_pass else await _newest_stored(bot, channel_id, str(thread.id))
        after = discord.Object(newest) if newest else cutoff
        try:
            async for page in _pages(
                thread.history(limit=limit or None, after=after, oldest_first=True)
            ):
                if not await save(page):
                    return
        except discord.Forbidden:
            continue

    if first_pass:
        async with session_scope(bot.sessionmaker) as session:
            row = await session.get(Channel, channel_id)
            if row is not None and row.is_allowed:
                row.backfill_completed_at = datetime.now(UTC)
    log.info(
        "discord.backfill_done", channel_id=channel_external_id, first_pass=first_pass, stored=total
    )
