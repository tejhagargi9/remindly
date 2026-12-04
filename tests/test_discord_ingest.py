"""Turning Discord messages into stored messages (remindly_discord.ingest)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import discord

from remindly_discord.ingest import message_info, parent_channel_id

SENT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def thread(thread_id: int, parent_id: int) -> Any:
    t = MagicMock(spec=discord.Thread)
    t.id, t.parent_id = thread_id, parent_id
    return t


def fake_message(**overrides: Any) -> Any:
    base: dict[str, Any] = {
        "id": 10,
        "author": SimpleNamespace(id=7, bot=False, display_name="Dana"),
        "type": discord.MessageType.default,
        "guild": SimpleNamespace(id=1),
        "clean_content": "  launch moved to the 18th  ",
        "channel": SimpleNamespace(id=100),
        "reference": None,
        "created_at": SENT,
        "edited_at": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_channel_message() -> None:
    info = message_info(fake_message())
    assert info is not None
    assert (info.external_id, info.channel_external_id, info.author_name) == ("10", "100", "Dana")
    assert info.content == "launch moved to the 18th"
    assert info.platform_thread_id is None and info.reply_to_external_id is None


def test_thread_message_belongs_to_the_parent_channel() -> None:
    info = message_info(fake_message(channel=thread(555, 100)))
    assert info is not None
    assert (info.channel_external_id, info.platform_thread_id) == ("100", "555")


def test_replies_keep_their_target() -> None:
    info = message_info(
        fake_message(type=discord.MessageType.reply, reference=SimpleNamespace(message_id=9))
    )
    assert info is not None and info.reply_to_external_id == "9"


def test_skipped_messages() -> None:
    assert (
        message_info(fake_message(author=SimpleNamespace(id=1, bot=True, display_name="b"))) is None
    )
    assert message_info(fake_message(type=discord.MessageType.pins_add)) is None
    assert message_info(fake_message(clean_content="   ")) is None  # e.g. image only
    assert message_info(fake_message(guild=None)) is None


def test_parent_channel_id() -> None:
    assert parent_channel_id(SimpleNamespace(id=5)) == 5
    assert parent_channel_id(thread(6, 5)) == 5
