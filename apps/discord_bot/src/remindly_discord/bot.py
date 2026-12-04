"""The Remindly Discord bot: install tracking and admin setup (Phase 1a).

Message ingest and /remindly come in later phases.
"""

from __future__ import annotations

import discord
from discord import app_commands
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from remindly_core import db
from remindly_core.config import Settings
from remindly_core.db import session_scope
from remindly_core.models import Platform
from remindly_core.observability import get_logger
from remindly_core.workspaces import (
    delete_channel,
    get_workspace,
    reconcile_workspaces,
    record_install,
    remove_workspace,
    upsert_channel,
)
from remindly_discord import setup_command
from remindly_discord.channels import channel_info, is_readable_type, readable_channels

log = get_logger(__name__)


def build_intents() -> discord.Intents:
    intents = discord.Intents.none()
    intents.guilds = True  # servers and channels
    intents.guild_messages = True  # message events (used from Phase 1b)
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

    async def setup_hook(self) -> None:
        await db.ping(self.engine)
        setup_command.register(self)
        await self._sync_commands()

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
        await super().close()
        await self.engine.dispose()

    # --- Install lifecycle ---------------------------------------------------

    async def on_ready(self) -> None:
        """Catch up on anything that happened while the bot was offline."""
        async with session_scope(self.sessionmaker) as session:
            for guild in self.guilds:
                await record_install(
                    session,
                    platform=Platform.DISCORD,
                    external_id=str(guild.id),
                    name=guild.name,
                    channels=readable_channels(guild),
                )
            removed = await reconcile_workspaces(
                session, Platform.DISCORD, [str(g.id) for g in self.guilds]
            )
        log.info("discord.ready", user=str(self.user), guilds=len(self.guilds), removed=removed)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        async with session_scope(self.sessionmaker) as session:
            await record_install(
                session,
                platform=Platform.DISCORD,
                external_id=str(guild.id),
                name=guild.name,
                channels=readable_channels(guild),
            )
        log.info("discord.installed", guild_id=str(guild.id))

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
