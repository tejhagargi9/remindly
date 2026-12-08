"""What Remindly asks Slack for, and the links that ask for it.

One place for the scopes, so the OAuth flow, `slack-manifest.yml` and the
README can't drift apart (`tests/test_slack_links.py` checks the manifest
against these).
"""

from __future__ import annotations

# What the bot itself can do. Deliberately tiny: the bot needs to receive
# /remindly and to be able to speak in a channel.
BOT_SCOPES = (
    "commands",
    "chat:write",
)

# What Remindly does *as the person* running a check.
#
# A check searches Slack live with the person's own token, so it can only ever
# see what they can already see, and nothing has to be stored. `chat:write`
# lets the Send button post the finished message as them.
#
# Note what is *not* here: `search:read.im` and `search:read.mpim`. Remindly
# checks drafts against what the team said in channels, so it never asks to
# read anyone's DMs.
USER_SCOPES = (
    "chat:write",
    "search:read.public",
    "search:read.private",
    "search:read.users",
)


# "Sign in with Slack" for the dashboard (OpenID Connect): who you are, nothing
# else. Requested on their own by the sign-in, never by the connect flow, so
# opening the dashboard can't widen anyone's token — and a token never needs
# them, which is why `missing_scopes` doesn't look for them.
SIGN_IN_SCOPES = (
    "openid",
    "profile",
)


def missing_scopes(granted: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """User scopes Remindly needs that this token doesn't have.

    A token granted before a scope was added keeps working for everything else,
    so checks degrade instead of breaking: the person is asked to reconnect.
    """
    have = set(granted)
    return tuple(scope for scope in USER_SCOPES if scope not in have)


def install_url(public_api_url: str) -> str:
    """Where to send someone to install Remindly or connect their account.

    Slack's OAuth URL is built by Bolt (it carries a single-use state), so this
    points at Remindly's own install route rather than slack.com.
    """
    return f"{public_api_url.rstrip('/')}/slack/install"
