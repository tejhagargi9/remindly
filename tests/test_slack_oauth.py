"""The Slack OAuth plumbing: state, request verification, and route mounting."""

from __future__ import annotations

import httpx
import pytest
from asgi_lifespan import LifespanManager
from pydantic import SecretStr
from slack_sdk.oauth.installation_store.models.installation import Installation
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.main import create_app
from remindly_api.slack.installation_store import PostgresInstallationStore
from remindly_api.slack.state_store import KEY_PREFIX, RedisOAuthStateStore
from remindly_core.config import Settings
from remindly_core.crypto import TokenCipher, generate_key
from remindly_core.slack_links import BOT_SCOPES, USER_SCOPES


class FakeRedis:
    """Just the two operations the state store uses."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.expirations: dict[str, int | None] = {}

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.values[key] = value
        self.expirations[key] = ex

    async def delete(self, key: str) -> int:
        return 1 if self.values.pop(key, None) is not None else 0


# --- The state store ---------------------------------------------------------


async def test_state_is_single_use() -> None:
    """The whole point of `state`: a replayed callback must not be accepted."""
    redis = FakeRedis()
    store = RedisOAuthStateStore(redis)  # type: ignore[arg-type]

    state = await store.async_issue()
    assert await store.async_consume(state) is True
    assert await store.async_consume(state) is False


async def test_unknown_and_empty_states_are_rejected() -> None:
    store = RedisOAuthStateStore(FakeRedis())  # type: ignore[arg-type]
    assert await store.async_consume("made-up") is False
    assert await store.async_consume("") is False


async def test_states_are_unguessable_and_expire() -> None:
    redis = FakeRedis()
    store = RedisOAuthStateStore(redis, expiration_seconds=42)  # type: ignore[arg-type]

    states = {await store.async_issue() for _ in range(50)}
    assert len(states) == 50
    assert all(len(s) >= 32 for s in states)
    assert set(redis.expirations.values()) == {42}
    assert all(key.startswith(KEY_PREFIX) for key in redis.values)


# --- Mounting ----------------------------------------------------------------


def _slack_settings() -> Settings:
    return Settings(
        environment="test",
        _env_file=None,
        slack_client_id="123.456",
        slack_client_secret=SecretStr("client-secret"),
        slack_signing_secret=SecretStr("signing-secret"),
        token_encryption_key=SecretStr(generate_key()),
        database_url="postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none",
        redis_url="redis://127.0.0.1:1/0",
    )


async def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_slack_routes_are_absent_until_slack_is_configured(settings: Settings) -> None:
    settings.database_url = "postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"
    settings.redis_url = "redis://127.0.0.1:1/0"
    assert settings.slack_enabled is False

    app = create_app(settings)
    async with LifespanManager(app):
        client = await _client(app)
        async with client:
            install = await client.get("/install/slack")
            events = await client.post("/slack/events", json={})

    assert install.status_code == 503
    assert "SLACK_CLIENT_ID" in install.json()["missing"]
    assert events.status_code == 404  # not mounted at all


async def test_a_missing_encryption_key_alone_disables_slack() -> None:
    """Remindly never stores a token it can't encrypt, so this must be fatal."""
    settings = _slack_settings()
    settings.token_encryption_key = None
    assert settings.slack_enabled is False
    assert settings.missing_slack_settings() == ["TOKEN_ENCRYPTION_KEY"]


async def test_install_link_redirects_once_configured() -> None:
    settings = _slack_settings()
    app = create_app(settings)
    async with LifespanManager(app):
        client = await _client(app)
        async with client:
            response = await client.get("/install/slack")

    assert response.status_code == 307
    assert response.headers["location"] == "http://localhost:8000/slack/install"


async def test_slack_events_rejects_an_unsigned_request() -> None:
    """Anyone can POST to this URL; only Slack can sign the body."""
    settings = _slack_settings()
    app = create_app(settings)
    async with LifespanManager(app):
        client = await _client(app)
        async with client:
            response = await client.post(
                "/slack/events",
                content=b"command=%2Fremindly&text=hello&team_id=T1&user_id=U1",
                headers={"content-type": "application/x-www-form-urlencoded"},
            )

    assert response.status_code == 401


@pytest.mark.integration
async def test_the_installation_store_round_trips_what_bolt_gives_it(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Bolt hands us its own objects; this is the translation both ways."""
    store = PostgresInstallationStore(sessionmaker, TokenCipher(generate_key()))
    await store.async_save(
        Installation(
            app_id="A1",
            team_id="T1",
            team_name="Acme",
            bot_token="xoxb-bot",
            bot_id="B1",
            bot_user_id="UBOT",
            # Slack sends scopes as one comma-separated string.
            bot_scopes="commands,chat:write",
            user_id="U1",
            user_token="xoxp-user",
            user_scopes=",".join(USER_SCOPES),
        )
    )

    bot = await store.async_find_bot(enterprise_id=None, team_id="T1")
    assert bot is not None
    assert (bot.bot_token, bot.bot_id, bot.bot_user_id) == ("xoxb-bot", "B1", "UBOT")
    assert bot.bot_scopes == ["commands", "chat:write"]
    assert bot.team_name == "Acme"

    mine = await store.async_find_installation(enterprise_id=None, team_id="T1", user_id="U1")
    assert mine is not None and mine.user_token == "xoxp-user"
    assert mine.user_scopes == list(USER_SCOPES)

    # Someone in the workspace who hasn't connected: the bot is there, they aren't.
    theirs = await store.async_find_installation(enterprise_id=None, team_id="T1", user_id="U2")
    assert theirs is not None and theirs.bot_token == "xoxb-bot"
    assert theirs.user_token is None

    # A revoked token is gone, and so is the install after an uninstall.
    await store.async_delete_installation(enterprise_id=None, team_id="T1", user_id="U1")
    after = await store.async_find_installation(enterprise_id=None, team_id="T1", user_id="U1")
    assert after is not None and after.user_token is None
    await store.async_delete_all(enterprise_id=None, team_id="T1")
    assert await store.async_find_bot(enterprise_id=None, team_id="T1") is None


@pytest.mark.integration
async def test_install_starts_slacks_oauth_flow(migrated_db: str) -> None:
    """GET /slack/install issues a state in Redis and sends you to Slack."""
    settings = _slack_settings()
    settings.database_url = migrated_db
    settings.redis_url = Settings(environment="test", _env_file=None).redis_url

    app = create_app(settings)
    async with LifespanManager(app):
        client = await _client(app)
        async with client:
            response = await client.get("/slack/install", follow_redirects=False)

    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith("https://slack.com/oauth/v2/authorize")
    assert "client_id=123.456" in location
    assert "state=" in location
    assert "redirect_uri=http://localhost:8000/slack/oauth_redirect" in location
    # Both halves are asked for on one consent screen, so nobody consents twice.
    assert f"scope={','.join(BOT_SCOPES)}" in location
    assert f"user_scope={','.join(USER_SCOPES)}" in location
    # And the DM scopes are not among them.
    assert "search:read.im" not in location


async def test_cancelling_the_install_goes_back_to_the_dashboard() -> None:
    """Cancel on Slack's Allow page lands on the dashboard, which explains and
    offers to install again, rather than Bolt's bare "Oops" page."""
    from remindly_api.dashboard.auth import _landing

    settings = _slack_settings()
    app = create_app(settings)
    async with LifespanManager(app):
        client = await _client(app)
        async with client:
            response = await client.get(
                "/slack/oauth_redirect",
                params={"error": "access_denied", "state": "whatever"},
                follow_redirects=False,
            )

    assert response.status_code == 302
    assert response.headers["location"] == _landing(settings, error="install_cancelled")
    assert response.headers["location"].endswith("?error=install_cancelled")
