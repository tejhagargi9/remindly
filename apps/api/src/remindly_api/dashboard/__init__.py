"""The dashboard's API: signing in with Slack or Discord, and the numbers it shows."""

from __future__ import annotations

from remindly_api.dashboard import auth, discord_auth, routes

__all__ = ["auth", "discord_auth", "routes"]
