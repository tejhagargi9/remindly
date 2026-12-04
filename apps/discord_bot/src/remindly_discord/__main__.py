"""Run the Discord bot, or print its install link.

python -m remindly_discord           # run the bot
python -m remindly_discord invite    # print the link that adds it to a server
"""

from __future__ import annotations

import sys

from remindly_core.config import get_settings
from remindly_core.discord_links import invite_url
from remindly_core.observability import configure_observability, get_logger

log = get_logger(__name__)


def main(argv: list[str]) -> int:
    settings = get_settings()

    if argv[:1] == ["invite"]:
        if not settings.discord_client_id:
            print("Set DISCORD_CLIENT_ID in .env first.", file=sys.stderr)
            return 1
        print(invite_url(settings.discord_client_id))
        return 0

    configure_observability(settings, service="discord_bot")
    if settings.discord_bot_token is None:
        log.error("discord.missing_token", hint="Set DISCORD_BOT_TOKEN in .env")
        return 1

    from remindly_discord.bot import RemindlyBot

    bot = RemindlyBot(settings)
    bot.run(settings.discord_bot_token.get_secret_value(), log_handler=None)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
