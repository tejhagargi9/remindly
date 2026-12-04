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
