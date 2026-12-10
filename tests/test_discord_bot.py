"""The Discord bot's install and channel events, with stand-in Discord objects."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import discord
import pytest
from sqlalchemy import select

from remindly_core.config import Settings
from remindly_core.models import Channel, Platform
from remindly_core.workspaces import get_workspace, list_channels
from remindly_discord.bot import RemindlyBot, build_intents
from remindly_discord.channels import missing_read_permissions, readable_channels
from remindly_discord.setup_command import summary_text

T = discord.ChannelType


def fake_channel(cid: int, name: str, kind: discord.ChannelType = T.text, guild: Any = None) -> Any:
    return SimpleNamespace(id=cid, name=name, type=kind, guild=guild)


def fake_guild(gid: int, name: str, channels: list[Any]) -> Any:
    guild = SimpleNamespace(id=gid, name=name, channels=channels)
    for c in channels:
        c.guild = guild
    return guild


def test_intents_include_message_content() -> None:
    intents = build_intents()
    assert intents.guilds and intents.guild_messages and intents.message_content
    assert not intents.members  # not needed, and privileged


def test_only_readable_channel_types_are_tracked() -> None:
    guild = fake_guild(
        1,
        "Acme",
        [
            fake_channel(10, "payments"),
            fake_channel(11, "announcements", T.news),
            fake_channel(12, "questions", T.forum),
            fake_channel(13, "Voice", T.voice),
            fake_channel(14, "Projects", T.category),
        ],
    )
    assert [c.name for c in readable_channels(guild)] == ["payments", "announcements", "questions"]


def test_missing_read_permissions() -> None:
    assert (
        missing_read_permissions(discord.Permissions(view_channel=True, read_message_history=True))
        == []
    )
    assert missing_read_permissions(discord.Permissions.none()) == ["View Channel"]
    assert missing_read_permissions(discord.Permissions(view_channel=True)) == [
        "Read Message History"
    ]


def test_summary_text() -> None:
    a = Channel(external_id="10", name="payments")
    b = Channel(external_id="11", name="db-changes")
    text = summary_text(
        [a, b], [Channel(external_id="12", name="old")], {"11": ["Read Message History"]}
    )
    assert "Remindly reads 2 channels: <#10>, <#11>." in text
    assert "forgot everything it stored from <#12>" in text
    assert "can't read <#11> yet. Give it Read Message History" in text
    assert summary_text([], [], {}) == "Saved. Remindly doesn't read any channels now."
    assert "1 channel:" in summary_text([a], [], {})


@pytest.fixture
async def bot(migrated_db: str) -> Any:
    settings = Settings(environment="test", database_url=migrated_db, _env_file=None)
    b = RemindlyBot(settings)
    yield b
    await b.engine.dispose()


def _gid() -> int:
    return uuid4().int >> 72  # unique per test run, fits a Discord-sized id


@pytest.mark.integration
async def test_join_rename_channel_events_and_remove(bot: RemindlyBot) -> None:
    gid = _gid()
    guild = fake_guild(
        gid, "Acme", [fake_channel(gid + 1, "payments"), fake_channel(gid + 2, "Voice", T.voice)]
    )

    await bot.on_guild_join(guild)
    async with bot.sessionmaker() as s:
        ws = await get_workspace(s, Platform.DISCORD, str(gid))
        assert ws is not None and ws.name == "Acme"
        assert [c.name for c in await list_channels(s, ws)] == ["payments"]

    new = fake_channel(gid + 3, "launch", guild=guild)
    await bot.on_guild_channel_create(new)
    renamed = fake_channel(gid + 3, "launch-plan", guild=guild)
    await bot.on_guild_channel_update(new, renamed)
    await bot.on_guild_channel_delete(fake_channel(gid + 1, "payments", guild=guild))
    await bot.on_guild_update(guild, fake_guild(gid, "Acme Inc", []))

    async with bot.sessionmaker() as s:
        ws = await get_workspace(s, Platform.DISCORD, str(gid))
        assert ws is not None and ws.name == "Acme Inc"
        assert [c.name for c in await list_channels(s, ws)] == ["launch-plan"]

    await bot.on_guild_remove(guild)
    async with bot.sessionmaker() as s:
        assert await get_workspace(s, Platform.DISCORD, str(gid)) is None
        left = await s.execute(select(Channel).where(Channel.external_id == str(gid + 3)))
        assert left.first() is None


@pytest.mark.integration
async def test_ready_catches_up_on_joins_and_removals(
    bot: RemindlyBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept, removed_while_offline = _gid(), _gid()
    await bot.on_guild_join(fake_guild(removed_while_offline, "Old", []))

    current = [fake_guild(kept, "Still here", [fake_channel(kept + 1, "general")])]
    monkeypatch.setattr(RemindlyBot, "guilds", property(lambda self: current))
    monkeypatch.setattr(RemindlyBot, "user", property(lambda self: "remindly#0001"))
    await bot.on_ready()

    async with bot.sessionmaker() as s:
        assert await get_workspace(s, Platform.DISCORD, str(kept)) is not None
        assert await get_workspace(s, Platform.DISCORD, str(removed_while_offline)) is None
    await bot.on_guild_remove(current[0])


@pytest.mark.integration
async def test_hidden_channel_names_do_not_overwrite_real_ones(bot: RemindlyBot) -> None:
    gid = _gid()
    launch = fake_channel(gid + 1, "launch")
    guild = fake_guild(gid, "Acme", [launch])
    await bot.on_guild_join(guild)

    # The bot loses View Channel: Discord sends the channel with a hidden name.
    hidden = fake_channel(gid + 1, "___hidden___", guild=guild)
    await bot.on_guild_channel_update(launch, hidden)
    # A brand-new channel it can't see still gets a readable placeholder.
    await bot.on_guild_channel_create(fake_channel(gid + 2, "___hidden___", guild=guild))

    async with bot.sessionmaker() as s:
        ws = await get_workspace(s, Platform.DISCORD, str(gid))
        assert ws is not None
        names = {c.external_id: c.name for c in await list_channels(s, ws)}
    assert names == {str(gid + 1): "launch", str(gid + 2): "hidden channel"}
    await bot.on_guild_remove(guild)


async def test_saving_an_untouched_picker_keeps_the_current_channels() -> None:
    """Regression: discord.py reports an untouched picker as empty, which used to
    wipe every allowed channel when an admin just opened setup and clicked Save."""
    import discord

    from remindly_discord.setup_command import SetupView

    view = SetupView(None, owner_id=1, defaults=[discord.Object(id=11), discord.Object(id=22)])  # type: ignore[arg-type]
    assert view.picker.values == []  # what discord.py reports before any change
    assert view.selected == ["11", "22"]  # what Save applies
