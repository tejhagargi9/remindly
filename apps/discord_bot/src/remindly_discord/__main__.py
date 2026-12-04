"""Discord gateway bot. Phase 0: logs in and reports which servers it's in.

Run with: python -m remindly_discord
Phase 1 adds message ingest (only allowed channels) and the /remindly command.
"""

from __future__ import annotations

import sys

import discord

from remindly_core.config import get_settings
from remindly_core.observability import configure_observability, get_logger

log = get_logger(__name__)


def build_intents() -> discord.Intents:
    intents = discord.Intents.none()
    intents.guilds = True
    intents.guild_messages = True
    # Privileged: must also be switched on in the Developer Portal.
    intents.message_content = True
    return intents


class RemindlyBot(discord.Client):
    async def on_ready(self) -> None:
        log.info(
            "discord.ready",
            user=str(self.user),
            guilds=len(self.guilds),
        )


def main() -> int:
    settings = get_settings()
    configure_observability(settings, service="discord_bot")
    if settings.discord_bot_token is None:
        log.error("discord.missing_token", hint="Set DISCORD_BOT_TOKEN in .env")
        return 1
    bot = RemindlyBot(intents=build_intents())
    bot.run(settings.discord_bot_token.get_secret_value(), log_handler=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
