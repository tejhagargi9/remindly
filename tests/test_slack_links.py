"""The Slack manifest and the code must ask for the same scopes.

If they drift, the symptom in production is an `missing_scope` error in the
middle of someone's check, which is a terrible place to find out.
"""

from __future__ import annotations

import os
from typing import Any

import pytest
import yaml

from remindly_api.dashboard.auth import CALLBACK_PATH
from remindly_core.slack_links import (
    BOT_SCOPES,
    SIGN_IN_SCOPES,
    USER_SCOPES,
    install_url,
    missing_scopes,
)

MANIFEST_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "slack-manifest.yml"
)


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    with open(MANIFEST_PATH, encoding="utf-8") as f:
        loaded: dict[str, Any] = yaml.safe_load(f)
    return loaded


def test_manifest_scopes_match_the_code(manifest: dict[str, Any]) -> None:
    scopes = manifest["oauth_config"]["scopes"]
    assert scopes["bot"] == list(BOT_SCOPES)
    assert scopes["user"] == list(USER_SCOPES) + list(SIGN_IN_SCOPES)


def test_signing_in_never_widens_a_token() -> None:
    """The dashboard sign-in asks who you are; the connect flow asks for work."""
    assert not set(SIGN_IN_SCOPES) & set(USER_SCOPES)
    assert set(SIGN_IN_SCOPES) <= {"openid", "profile", "email"}


def test_remindly_never_asks_to_read_dms(manifest: dict[str, Any]) -> None:
    """A promise in the positioning, so it's a test, not a comment."""
    private_to_a_person = {"search:read.im", "search:read.mpim", "im:history", "mpim:history"}
    scopes = manifest["oauth_config"]["scopes"]
    requested = set(scopes["bot"]) | set(scopes["user"]) | set(BOT_SCOPES) | set(USER_SCOPES)
    assert not requested & private_to_a_person


def test_manifest_subscribes_to_uninstall_and_revocation(manifest: dict[str, Any]) -> None:
    """Without these, a removed app would leave data behind and retry dead tokens."""
    events = manifest["settings"]["event_subscriptions"]["bot_events"]
    assert "app_uninstalled" in events
    assert "tokens_revoked" in events


def test_manifest_urls_are_https_and_point_at_one_path(manifest: dict[str, Any]) -> None:
    """Slack requires HTTPS, and Bolt dispatches everything from /slack/events."""
    command = manifest["features"]["slash_commands"][0]
    assert command["command"] == "/remindly"
    urls = [
        command["url"],
        manifest["settings"]["event_subscriptions"]["request_url"],
        manifest["settings"]["interactivity"]["request_url"],
    ]
    assert all(url.startswith("https://") for url in urls)
    assert all(url.endswith("/slack/events") for url in urls)
    redirects = manifest["oauth_config"]["redirect_urls"]
    api = urls[0].removesuffix("/slack/events")
    assert redirects == [f"{api}/slack/oauth_redirect", f"{api}{CALLBACK_PATH}"]


def test_install_url_is_remindlys_own_route() -> None:
    assert install_url("https://api.remindly.space") == "https://api.remindly.space/slack/install"
    # A trailing slash in the setting mustn't double up.
    assert install_url("https://api.remindly.space/") == "https://api.remindly.space/slack/install"


def test_missing_scopes_spots_a_token_granted_before_a_scope_was_added() -> None:
    assert missing_scopes(list(USER_SCOPES)) == ()
    assert missing_scopes([]) == USER_SCOPES
    older = [s for s in USER_SCOPES if s != "search:read.private"]
    assert missing_scopes(older) == ("search:read.private",)
