"""/remindly-setup: admins choose which channels Remindly may read."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands

from remindly_core.db import session_scope
from remindly_core.models import Channel, Platform
from remindly_core.observability import get_logger
from remindly_core.workspaces import (
    get_workspace,
    list_channels,
    record_install,
    set_allowed_channels,
)
from remindly_discord.channels import (
    READABLE_CHANNEL_TYPES,
    missing_read_permissions,
    readable_channels,
)

if TYPE_CHECKING:
    from remindly_discord.bot import RemindlyBot

log = get_logger(__name__)

# Discord's limit for one select menu.
MAX_SELECTABLE = 25

INTRO = (
    "**Choose the channels Remindly can read**\n"
    "Remindly only reads the channels you pick here. It uses them to remember "
    "decisions, PRs, promises and open questions, so it can tell your team what "
    "their message is missing before they send it.\n"
    "Taking a channel off the list makes Remindly forget everything it stored from it."
)


def _mention(channel: Channel) -> str:
    return f"<#{channel.external_id}>"


def summary_text(
    allowed: list[Channel],
    removed: list[Channel],
    cannot_read: dict[str, list[str]],
) -> str:
    """The confirmation shown after saving. Pure, so it can be unit tested."""
    if allowed:
        names = ", ".join(_mention(c) for c in allowed)
        noun = "channel" if len(allowed) == 1 else "channels"
        lines = [f"Saved. Remindly reads {len(allowed)} {noun}: {names}."]
    else:
        lines = ["Saved. Remindly doesn't read any channels now."]
    if removed:
        lines.append(
            "Remindly forgot everything it stored from "
            + ", ".join(_mention(c) for c in removed)
            + "."
        )
    for channel_id, missing in cannot_read.items():
        lines.append(
            f"Remindly can't read <#{channel_id}> yet. "
            f"Give it {' and '.join(missing)} in that channel's permissions."
        )
    return "\n".join(lines)


class ChannelPicker(discord.ui.ChannelSelect["SetupView"]):
    def __init__(self, defaults: list[discord.Object]) -> None:
        super().__init__(
            channel_types=list(READABLE_CHANNEL_TYPES),
            placeholder="Pick channels",
            min_values=0,
            max_values=MAX_SELECTABLE,
            default_values=defaults,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        # Remember the choice; it's applied on Save.
        if self.view is not None:
            self.view.selected = [str(c.id) for c in self.values]
        await interaction.response.defer()


class SetupView(discord.ui.View):
    def __init__(self, bot: RemindlyBot, owner_id: int, defaults: list[discord.Object]) -> None:
        super().__init__(timeout=600)
        self.bot = bot
        self.owner_id = owner_id
        self.picker = ChannelPicker(defaults)
        # What Save applies. Starts as the current allow-list: discord.py reports
        # an untouched picker as empty even though it shows the defaults, and
        # treating that as "no channels" would wipe everything on a plain Save.
        self.selected: list[str] = [str(d.id) for d in defaults]
        self.add_item(self.picker)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Only the person who ran /remindly-setup can change this.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Save", style=discord.ButtonStyle.primary, row=1)
    async def save(self, interaction: discord.Interaction, _: discord.ui.Button[SetupView]) -> None:
        guild = interaction.guild
        if guild is None:
            return
        selected = self.selected
        async with session_scope(self.bot.sessionmaker) as session:
            workspace = await get_workspace(session, Platform.DISCORD, str(guild.id))
            if workspace is None:  # e.g. the join event was missed
                workspace = await record_install(
                    session,
                    platform=Platform.DISCORD,
                    external_id=str(guild.id),
                    name=guild.name,
                    channels=readable_channels(guild),
                )
            change = await set_allowed_channels(session, workspace, selected)

        cannot_read: dict[str, list[str]] = {}
        for channel in change.allowed:
            guild_channel = guild.get_channel(int(channel.external_id))
            if guild_channel is not None:
                missing = missing_read_permissions(guild_channel.permissions_for(guild.me))
                if missing:
                    cannot_read[channel.external_id] = missing

        log.info(
            "discord.allow_list_saved",
            guild_id=str(guild.id),
            allowed=len(change.allowed),
            added=len(change.added),
            removed=len(change.removed),
        )
        self.stop()
        await interaction.response.edit_message(
            content=summary_text(change.allowed, change.removed, cannot_read), view=None
        )
        # Read the history of newly allowed channels in the background.
        for channel in change.added:
            if channel.external_id not in cannot_read:
                self.bot.backfiller.start(guild, channel.external_id)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, row=1)
    async def cancel(
        self, interaction: discord.Interaction, _: discord.ui.Button[SetupView]
    ) -> None:
        self.stop()
        await interaction.response.edit_message(content="Nothing changed.", view=None)


def register(bot: RemindlyBot) -> None:
    @bot.tree.command(name="remindly-setup", description="Choose which channels Remindly can read")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def remindly_setup(interaction: discord.Interaction) -> None:
        guild = interaction.guild
        # default_permissions hides the command, but server admins can override
        # that in Integrations settings, so check again here.
        if guild is None or not interaction.permissions.manage_guild:
            await interaction.response.send_message(
                "You need the Manage Server permission to choose Remindly's channels.",
                ephemeral=True,
            )
            return

        async with session_scope(bot.sessionmaker) as session:
            workspace = await get_workspace(session, Platform.DISCORD, str(guild.id))
            allowed = (
                [c for c in await list_channels(session, workspace) if c.is_allowed]
                if workspace
                else []
            )

        defaults = [discord.Object(id=int(c.external_id)) for c in allowed][:MAX_SELECTABLE]
        content = INTRO
        if len(allowed) > MAX_SELECTABLE:
            content += (
                f"\n\nRemindly reads {len(allowed)} channels, more than this menu can show. "
                f"Saving here keeps only the {MAX_SELECTABLE} you pick."
            )
        await interaction.response.send_message(
            content,
            view=SetupView(bot, interaction.user.id, defaults),
            ephemeral=True,
        )
