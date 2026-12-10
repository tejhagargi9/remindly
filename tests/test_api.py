import httpx
import pytest
from asgi_lifespan import LifespanManager

from remindly_api.main import create_app
from remindly_core.config import Settings


async def test_health_needs_no_dependencies(settings: Settings) -> None:
    settings.database_url = "postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"
    settings.redis_url = "redis://127.0.0.1:1/0"
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/health")
            ready = await client.get("/ready")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    # Dependencies are down, so readiness must say so rather than crash.
    assert ready.status_code == 503
    assert ready.json()["checks"] == {"database": "unavailable", "redis": "unavailable"}


@pytest.mark.integration
async def test_ready_with_real_dependencies(settings: Settings, migrated_db: str) -> None:
    settings.database_url = migrated_db
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ready = await client.get("/ready")
    assert ready.status_code == 200, ready.json()
    assert ready.json()["checks"] == {"database": "ok", "redis": "ok"}


async def _post(
    settings: Settings, path: str, body: dict[str, object], **headers: str
) -> httpx.Response:
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(path, json=body, headers=headers)


CHECK_BODY: dict[str, object] = {
    "platform": "discord",
    "workspace_external_id": "not-installed",
    "user_external_id": "u1",
    "draft": "Deploying the payments retry fix to staging",
}


@pytest.mark.integration
async def test_internal_endpoints_need_the_token(settings: Settings, migrated_db: str) -> None:
    from pydantic import SecretStr

    settings.database_url = migrated_db
    settings.internal_api_token = SecretStr("s3cret-token")
    missing = await _post(settings, "/internal/check", CHECK_BODY)
    wrong = await _post(settings, "/internal/check", CHECK_BODY, **{"x-internal-token": "nope"})
    right = await _post(
        settings, "/internal/check", CHECK_BODY, **{"x-internal-token": "s3cret-token"}
    )
    assert (missing.status_code, wrong.status_code) == (401, 401)
    assert right.status_code == 404  # authorised; this workspace just isn't installed


async def test_production_refuses_internal_calls_without_a_configured_token(
    settings: Settings,
) -> None:
    settings.environment = "production"  # no token configured
    settings.database_url = "postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"
    settings.redis_url = "redis://127.0.0.1:1/0"
    response = await _post(settings, "/internal/check", CHECK_BODY)
    assert response.status_code == 503


@pytest.mark.integration
async def test_feedback_for_an_unknown_nudge(settings: Settings, migrated_db: str) -> None:
    settings.database_url = migrated_db
    response = await _post(
        settings,
        "/internal/nudges/00000000-0000-0000-0000-000000000000/feedback",
        {"action": "added"},
    )
    assert response.status_code == 404
    bad = await _post(
        settings,
        "/internal/nudges/00000000-0000-0000-0000-000000000000/feedback",
        {"action": "loved_it"},
    )
    assert bad.status_code == 422


async def test_drafts_are_length_limited(settings: Settings) -> None:
    settings.database_url = "postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"
    settings.redis_url = "redis://127.0.0.1:1/0"
    response = await _post(settings, "/internal/check", {**CHECK_BODY, "draft": "x" * 5000})
    assert response.status_code == 422
