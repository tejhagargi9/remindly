"""Discord install links."""

from __future__ import annotations

from urllib.parse import urlencode

# View Channels + Send Messages + Read Message History. Nothing else: Remindly
# replies through interactions and only needs to read the channels it's allowed.
# ("Manage Webhooks" is added later, only if "Post via Remindly" is switched on.)
BOT_PERMISSIONS = (1 << 10) | (1 << 11) | (1 << 16)

BOT_SCOPES = ("bot", "applications.commands")


def invite_url(client_id: str, *, guild_id: str | None = None) -> str:
    """The link an admin opens to add Remindly to a Discord server."""
    params = {
        "client_id": client_id,
        "scope": " ".join(BOT_SCOPES),
        "permissions": str(BOT_PERMISSIONS),
        "integration_type": "0",  # install to a server, not a user account
    }
    if guild_id:
        params["guild_id"] = guild_id
        params["disable_guild_select"] = "true"
    return "https://discord.com/oauth2/authorize?" + urlencode(params)
