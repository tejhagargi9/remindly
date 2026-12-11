"""The Remindly Discord bot: install tracking, admin setup and message ingest.

The /remindly command comes in a later phase.
"""

from __future__ import annotations

import asyncio

import discord
from arq import ArqRedis, create_pool
from arq.connections import RedisSettings
from discord import app_commands
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from remindly_core import db, jobs
from remindly_core.config import Settings
from remindly_core.db import session_scope
from remindly_core.discord_links import RESYNC_CHANNEL
from remindly_core.ingest import (
    delete_messages,
    delete_platform_thread,
    edit_message,
)
from remindly_core.models import Platform
from remindly_core.observability import get_logger
from remindly_core.workspaces import (
    delete_channel,
    get_workspace,
    list_channels,
    reconcile_workspaces,
    remove_workspace,
    upsert_channel,
)
from remindly_discord import remindly_command, setup_command
from remindly_discord.channels import (
    channel_info,
    is_readable_type,
    record_guild,
)
from remindly_discord.ingest import Backfiller, parent_channel_id, store_page

log = get_logger(__name__)


def build_intents() -> discord.Intents:
    intents = discord.Intents.none()
    intents.guilds = True  # servers and channels
    intents.guild_messages = True  # message create/edit/delete
    # Privileged: also switch it on in the Developer Portal (Bot > Message Content Intent).
    intents.message_content = True
    return intents


class RemindlyBot(discord.Client):
    def __init__(self, settings: Settings) -> None:
        super().__init__(intents=build_intents())
        self.settings = settings
        self.tree = app_commands.CommandTree(self)
        self.engine: AsyncEngine = db.create_engine(settings)
        self.sessionmaker: async_sessionmaker[AsyncSession] = db.create_sessionmaker(self.engine)
        self.queue: ArqRedis
        self.backfiller = Backfiller(self)
        # "Post via Remindly" webhooks, by channel id.
        self.webhooks: dict[int, discord.Webhook] = {}
        self._resync_task: asyncio.Task[None] | None = None

    async def setup_hook(self) -> None:
        await db.ping(self.engine)
        self.queue = await create_pool(RedisSettings.from_dsn(self.settings.redis_url))
        setup_command.register(self)
        remindly_command.register(self)
        await self._sync_commands()
        self._resync_task = asyncio.create_task(self._listen_for_resync())

    async def _sync_commands(self) -> None:
        dev_guild = self.settings.discord_dev_guild_id
        if dev_guild:
            guild = discord.Object(id=int(dev_guild))
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("discord.commands_synced", scope="dev_guild", count=len(synced))
        else:
            synced = await self.tree.sync()
            log.info("discord.commands_synced", scope="global", count=len(synced))

    async def close(self) -> None:
        if self._resync_task is not None:
            self._resync_task.cancel()
        await super().close()
        if hasattr(self, "queue"):
            await self.queue.aclose()
        await self.engine.dispose()

    # --- Install lifecycle ---------------------------------------------------

    async def on_ready(self) -> None:
        """Catch up on anything that happened while the bot was offline."""
        async with session_scope(self.sessionmaker) as session:
            for guild in self.guilds:
                await record_guild(session, guild)
            removed = await reconcile_workspaces(
                session, Platform.DISCORD, [str(g.id) for g in self.guilds]
            )
        log.info("discord.ready", user=str(self.user), guilds=len(self.guilds), removed=removed)
        await self.sync_allowed_channels()

    async def sync_allowed_channels(self) -> None:
        """Backfill new channels and fetch what was missed while offline."""
        for guild in self.guilds:
            async with self.sessionmaker() as session:
                workspace = await get_workspace(session, Platform.DISCORD, str(guild.id))
                if workspace is None:
                    continue
                allowed = [
                    c.external_id for c in await list_channels(session, workspace) if c.is_allowed
                ]
            for channel_id in allowed:
                self.backfiller.start(guild, channel_id)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        async with session_scope(self.sessionmaker) as session:
            await record_guild(session, guild)
        log.info("discord.installed", guild_id=str(guild.id))

    async def _listen_for_resync(self) -> None:
        """Record a server the API says was just added to.

        Adding Remindly to a server the bot is already in — as after "Delete
        everything" on the dashboard — fires no guild-join event, so the API
        asks over Redis instead. Reconnects if Redis drops.
        """
        while not self.is_closed():
            try:
                pubsub = self.queue.pubsub()
                await pubsub.subscribe(RESYNC_CHANNEL)
                async for message in pubsub.listen():
                    if message.get("type") != "message":
                        continue
                    await self.resync_guild(
                        str(message["data"], "utf-8")
                        if isinstance(message["data"], bytes)
                        else str(message["data"])
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("discord.resync_listener_failed")
                await asyncio.sleep(5)

    async def resync_guild(self, guild_id: str) -> None:
        guild = self.get_guild(int(guild_id)) if guild_id.isdigit() else None
        if guild is None:
            return  # Not in it (yet): guild-join records it when the bot arrives.
        async with session_scope(self.sessionmaker) as session:
            await record_guild(session, guild)
        log.info("discord.resynced", guild_id=guild_id)

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        async with session_scope(self.sessionmaker) as session:
            deleted = await remove_workspace(session, Platform.DISCORD, str(guild.id))
        log.info("discord.uninstalled", guild_id=str(guild.id), data_deleted=deleted)

    async def on_guild_update(self, before: discord.Guild, after: discord.Guild) -> None:
        if before.name == after.name:
            return
        async with session_scope(self.sessionmaker) as session:
            workspace = await get_workspace(session, Platform.DISCORD, str(after.id))
            if workspace is not None:
                workspace.name = after.name

    # --- Channels --------------------------------------------------------------

    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        await self._upsert_channel(channel)

    async def on_guild_channel_update(
        self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel
    ) -> None:
        if before.name != after.name:
            await self._upsert_channel(after)

    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        if not is_readable_type(channel):
            return
        async with session_scope(self.sessionmaker) as session:
            workspace = await get_workspace(session, Platform.DISCORD, str(channel.guild.id))
            if workspace is not None:
                await delete_channel(session, workspace, str(channel.id))

    async def _upsert_channel(self, channel: discord.abc.GuildChannel) -> None:
        if not is_readable_type(channel):
            return
        async with session_scope(self.sessionmaker) as session:
            workspace = await get_workspace(session, Platform.DISCORD, str(channel.guild.id))
            if workspace is not None:
                await upsert_channel(session, workspace, channel_info(channel))

    # --- Messages ------------------------------------------------------------

    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None:
            return
        channel_id, stored = await store_page(
            self, message.guild.id, str(parent_channel_id(message.channel)), [message]
        )
        if channel_id is not None and stored:
            await jobs.enqueue_process_channel(self.queue, channel_id)

    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        if payload.guild_id is None or "content" not in payload.data:
            return
        message = payload.message
        content = message.clean_content if message is not None else str(payload.data["content"])
        edited_at = message.edited_at if message is not None else None
        async with session_scope(self.sessionmaker) as session:
            workspace = await get_workspace(session, Platform.DISCORD, str(payload.guild_id))
            if workspace is None:
                return
            stored = await edit_message(
                session, workspace, str(payload.message_id), content, edited_at
            )
            channel_id = stored.channel_id if stored is not None else None
        if channel_id is not None:
            await jobs.enqueue_process_channel(self.queue, channel_id)

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        await self._delete_messages(payload.guild_id, [str(payload.message_id)])

    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        await self._delete_messages(payload.guild_id, [str(i) for i in payload.message_ids])

    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) -> None:
        async with session_scope(self.sessionmaker) as session:
            workspace = await get_workspace(session, Platform.DISCORD, str(payload.guild_id))
            if workspace is None:
                return
            deleted = await delete_platform_thread(session, workspace, str(payload.thread_id))
        if deleted:
            log.info(
                "discord.thread_forgotten", thread_id=str(payload.thread_id), messages=len(deleted)
            )

    async def _delete_messages(self, guild_id: int | None, external_ids: list[str]) -> None:
        if guild_id is None:
            return
        async with session_scope(self.sessionmaker) as session:
            workspace = await get_workspace(session, Platform.DISCORD, str(guild_id))
            if workspace is None:
                return
            deleted = await delete_messages(session, workspace, external_ids)
        for channel_id in {m.channel_id for m in deleted}:
            await jobs.enqueue_process_channel(self.queue, channel_id)
