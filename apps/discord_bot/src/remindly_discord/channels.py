"""Turning Discord objects into the platform-neutral shapes remindly_core expects."""

from __future__ import annotations

import discord

from remindly_core.workspaces import ChannelInfo

# Channels whose messages Remindly can remember. Forum posts are threads inside
# a forum channel, so allowing the forum covers its posts (read in Phase 1b).
READABLE_CHANNEL_TYPES = (
    discord.ChannelType.text,
    discord.ChannelType.news,
    discord.ChannelType.forum,
)


def is_readable_type(channel: discord.abc.GuildChannel) -> bool:
    return channel.type in READABLE_CHANNEL_TYPES


# Discord sends this instead of the real name for channels the bot can't view.
HIDDEN_CHANNEL_NAME = "___hidden___"


def channel_info(channel: discord.abc.GuildChannel) -> ChannelInfo:
    name = None if channel.name == HIDDEN_CHANNEL_NAME else channel.name
    return ChannelInfo(external_id=str(channel.id), name=name)


def readable_channels(guild: discord.Guild) -> list[ChannelInfo]:
    return [channel_info(c) for c in guild.channels if is_readable_type(c)]


def missing_read_permissions(permissions: discord.Permissions) -> list[str]:
    """What the bot still needs in a channel to read it, in plain words."""
    # Without View Channel, Discord reports every other permission as missing
    # too, so asking for more would be guesswork.
    if not permissions.view_channel:
        return ["View Channel"]
    missing = []
    if not permissions.read_message_history:
        missing.append("Read Message History")
    return missing
