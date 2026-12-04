from urllib.parse import parse_qs, urlparse

import httpx

from remindly_api.main import create_app
from remindly_core.config import Settings
from remindly_core.discord_links import BOT_PERMISSIONS, invite_url


def test_invite_url_asks_for_minimal_permissions() -> None:
    url = urlparse(invite_url("123"))
    q = parse_qs(url.query)
    assert url.netloc == "discord.com" and url.path == "/oauth2/authorize"
    assert q["client_id"] == ["123"]
    assert q["scope"] == ["bot applications.commands"]
    # View Channels + Send Messages + Read Message History, nothing else.
    assert q["permissions"] == ["536939520"] and BOT_PERMISSIONS == 536939520
    assert "guild_id" not in q


def test_invite_url_for_one_server() -> None:
    q = parse_qs(urlparse(invite_url("123", guild_id="999")).query)
    assert q["guild_id"] == ["999"] and q["disable_guild_select"] == ["true"]


async def _get(settings: Settings, path: str) -> httpx.Response:
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


async def test_install_endpoint_redirects_to_discord(settings: Settings) -> None:
    settings.discord_client_id = "123"
    response = await _get(settings, "/install/discord")
    assert response.status_code == 307
    assert response.headers["location"] == invite_url("123")


async def test_install_endpoint_without_config(settings: Settings) -> None:
    response = await _get(settings, "/install/discord")
    assert response.status_code == 503
