"""Phase 2d: signing in to the dashboard with Slack, and what it can read.

The routers are mounted on the transactional `sessionmaker` fixture, so data a
test writes is visible to the endpoints and rolled back afterwards. Sessions
live in the real Redis, which is why these are integration tests: the session
store leans on pipelines and sets, and a fake would only test the fake.
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.dashboard import auth, discord_auth
from remindly_api.dashboard import routes as dashboard_routes
from remindly_core import dashboard, redis_client, sessions
from remindly_core.config import Settings
from remindly_core.crypto import generate_key
from remindly_core.models import (
    Check,
    Feedback,
    FeedbackAction,
    Install,
    InstallStatus,
    Nudge,
    NudgeKind,
    Platform,
    UserToken,
    Workspace,
)

pytestmark = pytest.mark.integration

ADMIN = "UADMIN"
MEMBER = "UMEMBER"
NOW = datetime.now(UTC)


# --- Fixtures ----------------------------------------------------------------


@pytest.fixture
def dash_settings(migrated_db: str) -> Settings:
    return Settings(
        environment="test",
        _env_file=None,
        database_url=migrated_db,
        slack_client_id="123.456",
        slack_client_secret=SecretStr("client-secret"),
        slack_signing_secret=SecretStr("signing-secret"),
        token_encryption_key=SecretStr(generate_key()),
        public_api_url="https://api.example.test",
        public_app_url="https://app.example.test",
    )


@pytest.fixture
async def redis(dash_settings: Settings) -> AsyncIterator[Redis]:
    client = redis_client.create_redis(dash_settings)
    try:
        await client.ping()
    except Exception:
        pytest.skip("Redis isn't reachable")
    yield client
    await client.aclose()


@pytest.fixture
def app(
    dash_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> FastAPI:
    app = FastAPI()
    app.include_router(auth.create_router(dash_settings, sessionmaker, redis))
    app.include_router(dashboard_routes.create_router(dash_settings, sessionmaker, redis))
    return app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://api.example.test") as c:
        yield c


async def make_workspace(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    team: str = "T1",
    name: str = "Acme",
    installed_by: str = ADMIN,
    installed: bool = True,
    platform: Platform = Platform.SLACK,
) -> uuid.UUID:
    async with sessionmaker() as db:
        workspace = Workspace(platform=platform, external_id=team, name=name)
        db.add(workspace)
        await db.flush()
        if installed:
            db.add(
                Install(
                    workspace_id=workspace.id,
                    status=InstallStatus.ACTIVE,
                    installed_by_external_user_id=installed_by,
                )
            )
        await db.commit()
        return workspace.id


async def make_check(
    sessionmaker: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    *,
    status: str = "nudged",
    nudges: list[tuple[NudgeKind, FeedbackAction | None]] | None = None,
    latency_ms: int = 1000,
    at: datetime | None = None,
) -> None:
    async with sessionmaker() as db:
        check = Check(
            workspace_id=workspace_id,
            user_external_id=MEMBER,
            channel_external_id="C1",
            draft_hash=uuid.uuid4().hex,
            status=status,
            message_type="deploy_notice",
            latency_ms=latency_ms,
        )
        if at is not None:
            check.created_at = at
        db.add(check)
        await db.flush()
        for kind, action in nudges or []:
            nudge = Nudge(check_id=check.id, kind=kind, text="", evidence=[], confidence=0.9)
            db.add(nudge)
            await db.flush()
            if action is not None:
                db.add(Feedback(nudge_id=nudge.id, action=action))
        await db.commit()


async def sign_in(
    client: httpx.AsyncClient,
    redis: Redis,
    settings: Settings,
    workspace_id: uuid.UUID,
    user: str = MEMBER,
    also: Sequence[uuid.UUID] = (),
) -> str:
    token = await sessions.start(
        redis,
        workspace_id=workspace_id,
        platform=Platform.SLACK,
        external_user_id=user,
        name="Dana",
        ttl_seconds=600,
        workspace_ids=also,
    )
    client.cookies.set(settings.session_cookie_name, token)
    return token


# --- Sessions ------------------------------------------------------------------


async def test_a_session_reads_back_and_signing_out_ends_it(redis: Redis) -> None:
    workspace_id = uuid.uuid4()
    token = await sessions.start(
        redis,
        workspace_id=workspace_id,
        platform=Platform.SLACK,
        external_user_id="U1",
        name="Dana",
        ttl_seconds=60,
    )
    session = await sessions.read(redis, token)
    assert session is not None
    assert (session.workspace_id, session.external_user_id, session.name) == (
        workspace_id,
        "U1",
        "Dana",
    )

    await sessions.end(redis, token)
    assert await sessions.read(redis, token) is None


async def test_redis_never_holds_a_working_token(redis: Redis) -> None:
    """A dump of Redis should not be a pile of credentials."""
    token = await sessions.start(
        redis,
        workspace_id=uuid.uuid4(),
        platform=Platform.SLACK,
        external_user_id="U1",
        name="",
        ttl_seconds=60,
    )
    assert await redis.exists(sessions.PREFIX + token) == 0
    assert not [k async for k in redis.scan_iter(f"*{token}*")]
    await sessions.end(redis, token)


async def test_a_session_expires(redis: Redis) -> None:
    before = {k async for k in redis.scan_iter(f"{sessions.PREFIX}*")}
    token = await sessions.start(
        redis,
        workspace_id=uuid.uuid4(),
        platform=Platform.SLACK,
        external_user_id="U1",
        name="",
        ttl_seconds=60,
    )
    [key] = {k async for k in redis.scan_iter(f"{sessions.PREFIX}*")} - before
    assert 0 < await redis.ttl(key) <= 60
    await sessions.end(redis, token)


@pytest.mark.parametrize("token", [None, "", "not-a-real-token"])
async def test_no_cookie_or_a_made_up_one_is_nobody(redis: Redis, token: str | None) -> None:
    assert await sessions.read(redis, token) is None


async def test_ending_a_workspace_signs_out_everyone_there_and_nobody_else(
    redis: Redis,
) -> None:
    here, elsewhere = uuid.uuid4(), uuid.uuid4()

    async def start(workspace_id: uuid.UUID) -> str:
        return await sessions.start(
            redis,
            workspace_id=workspace_id,
            platform=Platform.SLACK,
            external_user_id="U",
            name="",
            ttl_seconds=60,
        )

    ours = [await start(here), await start(here)]
    theirs = await start(elsewhere)

    assert await sessions.end_all(redis, here) == 2
    assert [await sessions.read(redis, t) for t in ours] == [None, None]
    assert await sessions.read(redis, theirs) is not None
    await sessions.end(redis, theirs)


# --- Signing in with Slack ------------------------------------------------------


def id_token(**claims: Any) -> str:
    """A JWT shaped like Slack's: header.payload.signature, base64url, unpadded."""

    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    payload = {"iss": "https://slack.com", "aud": "123.456", **claims}
    return f"{part({'alg': 'RS256', 'typ': 'JWT'})}.{part(payload)}.signature"


def slack_response(**claims: Any) -> dict[str, Any]:
    """What openid.connect.token really returns: who you are is *inside* the id_token."""
    base = {"sub": MEMBER, "https://slack.com/team_id": "T1", "name": "Dana"}
    return {"ok": True, "access_token": "xoxp-1", "token_type": "Bearer",
            "id_token": id_token(**{**base, **claims})}  # fmt: skip


@pytest.mark.parametrize(
    ("app_url", "path", "expected"),
    [
        # Production: app.remindly.space is itself the dashboard.
        ("https://app.example.test", "/", "https://app.example.test/"),
        # Development: it shares localhost with the marketing site.
        ("http://localhost:3000", "/app", "http://localhost:3000/app/"),
        ("http://localhost:3000", "app", "http://localhost:3000/app/"),
    ],
)
def test_signing_in_lands_on_the_dashboard(app_url: str, path: str, expected: str) -> None:
    """Not the marketing home page — a sign-in error arrives as ?error= here,
    and only the dashboard knows how to explain one."""
    settings = Settings(
        environment="test", _env_file=None, public_app_url=app_url, dashboard_path=path
    )
    assert auth._landing(settings) == f"{expected}?signed_in=1"
    assert auth._landing(settings, error="not_installed") == f"{expected}?error=not_installed"


def test_the_identity_comes_from_inside_the_id_token(dash_settings: Settings) -> None:
    assert auth.claims(dash_settings, slack_response(nonce="n"), nonce="n") == (
        "T1",
        MEMBER,
        "Dana",
    )


def test_a_token_from_another_sign_in_is_refused(dash_settings: Settings) -> None:
    """The nonce: a token issued for an earlier sign-in can't be replayed."""
    with pytest.raises(ValueError, match="nonce"):
        auth.claims(dash_settings, slack_response(nonce="old"), nonce="new")


def test_who_you_are_at_the_top_level_is_not_trusted(dash_settings: Settings) -> None:
    """The shape this was first written against, wrongly. Slack doesn't send it."""
    flat = {"ok": True, "sub": "U1", "https://slack.com/team_id": "T1", "name": "Dana"}
    with pytest.raises(ValueError, match="id_token"):
        auth.claims(dash_settings, flat, nonce="n")


def test_a_token_for_another_app_is_refused(dash_settings: Settings) -> None:
    with pytest.raises(ValueError, match="different app"):
        auth.claims(dash_settings, slack_response(aud="999.999", nonce="n"), nonce="n")


def test_a_token_from_someone_else_is_refused(dash_settings: Settings) -> None:
    with pytest.raises(ValueError, match="issuer"):
        auth.claims(dash_settings, slack_response(iss="https://evil.example", nonce="n"), nonce="n")


@pytest.mark.parametrize("token", ["", "not-a-jwt", "a.!!!.c", "a.bnVsbA.c"])
def test_an_unreadable_id_token_is_refused(dash_settings: Settings, token: str) -> None:
    with pytest.raises(ValueError):
        auth.claims(dash_settings, {"ok": True, "id_token": token}, nonce="n")


async def test_signing_in_asks_slack_who_you_are_and_nothing_more(
    client: httpx.AsyncClient, redis: Redis
) -> None:
    response = await client.get(auth.LOGIN_PATH)
    assert response.status_code == 302
    url = urlparse(response.headers["location"])
    query = parse_qs(url.query)

    assert f"{url.scheme}://{url.netloc}{url.path}" == auth.AUTHORIZE_URL
    # Identity only: not one of the scopes Remindly works with.
    assert query["scope"] == ["openid,profile"]
    assert query["redirect_uri"] == ["https://api.example.test/auth/slack/callback"]
    [state] = query["state"]
    [nonce] = query["nonce"]
    assert await redis.get(auth.STATE_PREFIX + state) == nonce


def _landing_error(response: httpx.Response) -> str | None:
    assert response.status_code == 302
    url = urlparse(response.headers["location"])
    assert f"{url.scheme}://{url.netloc}" == "https://app.example.test"
    errors = parse_qs(url.query).get("error")
    return errors[0] if errors else None


# The nonce the latest sign-in sent to Slack, so the fake Slack can echo it.
_sent: dict[str, str] = {}


async def start_login(client: httpx.AsyncClient) -> str:
    response = await client.get(auth.LOGIN_PATH)
    query = parse_qs(urlparse(response.headers["location"]).query)
    _sent["nonce"] = query["nonce"][0]
    return query["state"][0]


def slack_says(monkeypatch: pytest.MonkeyPatch, team: str = "T1", user: str = MEMBER) -> None:
    async def exchange(settings: Settings, code: str) -> dict[str, Any]:
        return slack_response(sub=user, nonce=_sent["nonce"], **{"https://slack.com/team_id": team})

    monkeypatch.setattr(auth, "exchange", exchange)


async def test_saying_no_at_slack_lands_back_on_the_dashboard(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get(auth.CALLBACK_PATH, params={"error": "access_denied"})
    assert _landing_error(response) == "access_denied"


async def test_a_made_up_state_is_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    slack_says(monkeypatch)
    response = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": "forged"})
    assert _landing_error(response) == "expired"


async def test_a_state_works_once(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await make_workspace(sessionmaker)
    slack_says(monkeypatch)
    state = await start_login(client)

    first = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": state})
    assert _landing_error(first) is None
    replay = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": state})
    assert _landing_error(replay) == "expired"


async def test_slack_failing_the_exchange_is_explained(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(settings: Settings, code: str) -> dict[str, Any]:
        raise ValueError("invalid_code")

    monkeypatch.setattr(auth, "exchange", broken)
    state = await start_login(client)
    response = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": state})
    assert _landing_error(response) == "slack"
    assert "set-cookie" not in response.headers


async def test_an_id_token_without_a_user_is_explained(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def exchange(settings: Settings, code: str) -> dict[str, Any]:
        return slack_response(sub="", nonce=_sent["nonce"])

    monkeypatch.setattr(auth, "exchange", exchange)
    state = await start_login(client)
    response = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": state})
    assert _landing_error(response) == "slack"


async def test_a_replayed_token_cannot_sign_in(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await make_workspace(sessionmaker)

    async def exchange(settings: Settings, code: str) -> dict[str, Any]:
        return slack_response(nonce="from-some-earlier-sign-in")

    monkeypatch.setattr(auth, "exchange", exchange)
    state = await start_login(client)
    response = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": state})
    assert _landing_error(response) == "slack"
    assert "set-cookie" not in response.headers


async def test_a_workspace_without_remindly_is_sent_to_install_it(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Signing in can't fix "not installed"; installing can, so go there.
    await make_workspace(sessionmaker, team="T1", installed=False)
    slack_says(monkeypatch, team="T1")
    state = await start_login(client)
    response = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": state})
    assert response.status_code == 302
    assert response.headers["location"] == "https://api.example.test/install/slack"
    assert "set-cookie" not in response.headers


async def test_a_workspace_slack_never_told_us_about_is_sent_to_install_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    slack_says(monkeypatch, team="TNOWHERE")
    state = await start_login(client)
    response = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": state})
    assert response.headers["location"] == "https://api.example.test/install/slack"
    assert "set-cookie" not in response.headers


async def test_signing_in_sets_a_cookie_scripts_cannot_read(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = await make_workspace(sessionmaker)
    slack_says(monkeypatch)
    state = await start_login(client)
    response = await client.get(auth.CALLBACK_PATH, params={"code": "c", "state": state})

    assert _landing_error(response) is None
    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith(f"{dash_settings.session_cookie_name}=")
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" in cookie

    token = response.cookies[dash_settings.session_cookie_name]
    session = await sessions.read(redis, token)
    assert session is not None and session.workspace_id == workspace_id
    await sessions.end(redis, token)


async def test_signing_out_ends_the_session_not_just_the_cookie(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    workspace_id = await make_workspace(sessionmaker)
    token = await sign_in(client, redis, dash_settings, workspace_id)

    response = await client.post(auth.LOGOUT_PATH)
    assert response.status_code == 200
    assert await sessions.read(redis, token) is None
    # A copy of the old cookie is worth nothing now.
    client.cookies.set(dash_settings.session_cookie_name, token)
    assert (await client.get("/dashboard/me")).status_code == 401


# --- What the dashboard reads ---------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/dashboard/me"), ("GET", "/dashboard/overview"), ("DELETE", "/dashboard/data")],
)
async def test_nothing_is_readable_signed_out(
    client: httpx.AsyncClient, method: str, path: str
) -> None:
    assert (await client.request(method, path)).status_code == 401


async def test_me_says_who_you_are_and_whether_you_installed_it(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    workspace_id = await make_workspace(sessionmaker, name="Acme")

    token = await sign_in(client, redis, dash_settings, workspace_id, user=MEMBER)
    me = (await client.get("/dashboard/me")).json()
    assert (me["user_id"], me["workspace"], me["platform"], me["is_admin"]) == (
        MEMBER,
        "Acme",
        "slack",
        False,
    )
    await sessions.end(redis, token)

    token = await sign_in(client, redis, dash_settings, workspace_id, user=ADMIN)
    assert (await client.get("/dashboard/me")).json()["is_admin"] is True
    await sessions.end(redis, token)


async def test_the_overview_counts_what_happened(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    workspace_id = await make_workspace(sessionmaker)
    await make_check(
        sessionmaker,
        workspace_id,
        nudges=[
            (NudgeKind.CONFLICT, FeedbackAction.ADDED),
            (NudgeKind.CONFLICT, FeedbackAction.DISMISSED),
            (NudgeKind.CHECKLIST, FeedbackAction.NOT_USEFUL),
        ],
        latency_ms=2000,
    )
    await make_check(sessionmaker, workspace_id, status="complete", latency_ms=1000)
    await make_check(sessionmaker, workspace_id, status="skipped", latency_ms=10)
    async with sessionmaker() as db:
        db.add(UserToken(workspace_id=workspace_id, external_user_id="U9"))
        await db.commit()

    token = await sign_in(client, redis, dash_settings, workspace_id)
    data = (await client.get("/dashboard/overview")).json()

    totals = data["totals"]
    assert (totals["checks"], totals["nudged"], totals["clean"], totals["skipped"]) == (
        3,
        1,
        1,
        1,
    )
    assert (totals["nudges"], totals["added"], totals["passed_over"], totals["not_useful"]) == (
        3,
        1,
        1,
        1,
    )
    assert totals["acted_on"] == pytest.approx(1 / 3, abs=0.001)
    assert totals["median_latency_ms"] == 1000
    assert data["members_connected"] == 1
    assert data["days"] == dash_settings.dashboard_default_days

    kinds = {k["kind"]: k for k in data["kinds"]}
    assert (kinds["conflict"]["shown"], kinds["conflict"]["added"]) == (2, 1)
    assert kinds["conflict"]["acted_on"] == 0.5
    assert (kinds["checklist"]["shown"], kinds["checklist"]["added"]) == (1, 0)
    assert sum(d["checks"] for d in data["daily"]) == 3
    await sessions.end(redis, token)


async def test_a_nudge_with_two_reactions_is_still_one_nudge(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    """Add, then Not useful (Discord allows both): one nudge, two reactions."""
    workspace_id = await make_workspace(sessionmaker)
    await make_check(sessionmaker, workspace_id, nudges=[(NudgeKind.CONFLICT, None)])
    async with sessionmaker() as db:
        nudge = (await db.execute(select(Nudge))).scalar_one()
        db.add(Feedback(nudge_id=nudge.id, action=FeedbackAction.ADDED))
        db.add(Feedback(nudge_id=nudge.id, action=FeedbackAction.NOT_USEFUL))
        await db.commit()

    token = await sign_in(client, redis, dash_settings, workspace_id)
    data = (await client.get("/dashboard/overview")).json()
    totals = data["totals"]
    assert (totals["nudges"], totals["added"], totals["not_useful"]) == (1, 1, 1)
    assert totals["acted_on"] == 1.0
    assert data["kinds"][0]["shown"] == 1
    await sessions.end(redis, token)


async def test_you_only_ever_see_your_own_workspace(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    ours = await make_workspace(sessionmaker, team="T1", name="Ours")
    theirs = await make_workspace(sessionmaker, team="T2", name="Theirs")
    await make_check(sessionmaker, theirs, nudges=[(NudgeKind.CONFLICT, FeedbackAction.ADDED)])

    token = await sign_in(client, redis, dash_settings, ours)
    data = (await client.get("/dashboard/overview")).json()
    assert data["workspace"] == "Ours"
    assert data["totals"]["checks"] == 0 and data["kinds"] == []
    await sessions.end(redis, token)


async def test_the_period_is_respected(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    workspace_id = await make_workspace(sessionmaker)
    await make_check(sessionmaker, workspace_id, at=NOW - timedelta(days=2))
    await make_check(sessionmaker, workspace_id, at=NOW - timedelta(days=40))

    token = await sign_in(client, redis, dash_settings, workspace_id)
    week = (await client.get("/dashboard/overview", params={"days": 7})).json()
    quarter = (await client.get("/dashboard/overview", params={"days": 90})).json()
    assert (week["days"], week["totals"]["checks"]) == (7, 1)
    assert (quarter["days"], quarter["totals"]["checks"]) == (90, 2)
    assert (await client.get("/dashboard/overview", params={"days": 9999})).status_code == 422
    await sessions.end(redis, token)


# --- Wiping a workspace -----------------------------------------------------------


async def test_only_the_installer_can_wipe(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    workspace_id = await make_workspace(sessionmaker)
    token = await sign_in(client, redis, dash_settings, workspace_id, user=MEMBER)

    response = await client.delete("/dashboard/data")
    assert response.status_code == 403
    async with sessionmaker() as db:
        assert await db.get(Workspace, workspace_id) is not None
    await sessions.end(redis, token)


async def test_wiping_deletes_everything_and_signs_everyone_out(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    workspace_id = await make_workspace(sessionmaker)
    await make_check(
        sessionmaker, workspace_id, nudges=[(NudgeKind.CONFLICT, FeedbackAction.ADDED)]
    )
    colleague = await sessions.start(
        redis,
        workspace_id=workspace_id,
        platform=Platform.SLACK,
        external_user_id=MEMBER,
        name="",
        ttl_seconds=600,
    )
    token = await sign_in(client, redis, dash_settings, workspace_id, user=ADMIN)

    response = await client.delete("/dashboard/data")
    assert response.status_code == 200
    assert response.json() == {"wiped": True, "sessions_ended": 2}
    assert dash_settings.session_cookie_name in response.headers["set-cookie"]

    async with sessionmaker() as db:
        assert await db.get(Workspace, workspace_id) is None
        for table in (Check, Install):
            rows = await db.execute(select(table).where(table.workspace_id == workspace_id))
            assert rows.first() is None, table.__tablename__
        # Nothing else is in this test's transaction, so "none left" is exact.
        assert (await db.execute(select(Nudge))).first() is None
        assert (await db.execute(select(Feedback))).first() is None
    assert await sessions.read(redis, token) is None
    assert await sessions.read(redis, colleague) is None


async def test_a_session_whose_workspace_was_wiped_is_told_so(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    """Wiped in another tab, or by a database admin: say so, don't 500."""
    workspace_id = await make_workspace(sessionmaker)
    token = await sign_in(client, redis, dash_settings, workspace_id)
    async with sessionmaker() as db:
        await dashboard.wipe(db, workspace_id)

    response = await client.get("/dashboard/me")
    assert response.status_code == 404
    await sessions.end(redis, token)


# --- Switching between workspaces -----------------------------------------------


async def test_a_session_can_be_told_about_several_workspaces(redis: Redis) -> None:
    """A Discord sign-in sees every server it shares with Remindly."""
    first, second = uuid.uuid4(), uuid.uuid4()
    token = await sessions.start(
        redis,
        workspace_id=first,
        platform=Platform.DISCORD,
        external_user_id="D1",
        name="Dana",
        ttl_seconds=60,
        workspace_ids=[second],
    )
    session = await sessions.read(redis, token)
    assert session is not None
    assert session.workspace_ids == (first, second)
    assert session.may_view(first) and session.may_view(second)
    assert not session.may_view(uuid.uuid4())


async def test_ending_any_of_its_workspaces_ends_the_session(redis: Redis) -> None:
    """Wiping one server has to sign out a session that could see it."""
    first, second = uuid.uuid4(), uuid.uuid4()
    token = await sessions.start(
        redis,
        workspace_id=first,
        platform=Platform.DISCORD,
        external_user_id="D1",
        name="Dana",
        ttl_seconds=60,
        workspace_ids=[second],
    )
    assert await sessions.end_all(redis, second) == 1
    assert await sessions.read(redis, token) is None


async def test_you_can_switch_to_a_workspace_you_signed_in_to(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    settings: Settings,
) -> None:
    mine = await make_workspace(sessionmaker, team="T1", name="Acme")
    other = await make_workspace(sessionmaker, team="T2", name="Beta")
    await sign_in(client, redis, settings, mine, also=[other])

    assert (await client.get("/dashboard/me")).json()["workspace"] == "Acme"
    switched = await client.get(f"/dashboard/me?workspace={other}")
    assert switched.status_code == 200
    assert switched.json()["workspace"] == "Beta"
    assert {w["name"] for w in switched.json()["workspaces"]} == {"Acme", "Beta"}

    overview = await client.get(f"/dashboard/overview?workspace={other}")
    assert overview.status_code == 200
    assert overview.json()["workspace"] == "Beta"


async def test_you_cannot_switch_to_one_you_didnt(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    settings: Settings,
) -> None:
    """The workspace is a query parameter, so this is the check that matters."""
    mine = await make_workspace(sessionmaker, team="T1", name="Acme")
    theirs = await make_workspace(sessionmaker, team="T2", name="Beta")
    await sign_in(client, redis, settings, mine)

    for path in ("/dashboard/me", "/dashboard/overview"):
        assert (await client.get(f"{path}?workspace={theirs}")).status_code == 403
    assert (await client.delete(f"/dashboard/data?workspace={theirs}")).status_code == 403


async def test_installing_one_workspace_doesnt_make_you_admin_of_another(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    settings: Settings,
) -> None:
    mine = await make_workspace(sessionmaker, team="T1", name="Acme", installed_by=ADMIN)
    other = await make_workspace(sessionmaker, team="T2", name="Beta", installed_by="SOMEONE")
    await sign_in(client, redis, settings, mine, user=ADMIN, also=[other])

    assert (await client.get("/dashboard/me")).json()["is_admin"] is True
    assert (await client.get(f"/dashboard/me?workspace={other}")).json()["is_admin"] is False
    # And the destructive one follows the same rule, not the session default.
    assert (await client.delete(f"/dashboard/data?workspace={other}")).status_code == 403


# --- Both platforms at once -----------------------------------------------------


async def test_signing_in_to_discord_keeps_slack(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    settings: Settings,
) -> None:
    """Connect both and you see both, not whichever you did last."""
    slack = await make_workspace(sessionmaker, team="T1", name="Acme")
    guild = await make_workspace(
        sessionmaker, team="G1", name="Zeta", platform=Platform.DISCORD, installed_by="D9"
    )
    await sign_in(client, redis, settings, slack, user=MEMBER)

    token = await auth.sign_in_keeping_the_other(
        redis,
        sessionmaker,
        cookie=client.cookies.get(settings.session_cookie_name),
        workspace_ids=[guild],
        platform=Platform.DISCORD,
        external_user_id="D1",
        name="Dana",
        ttl_seconds=600,
    )
    client.cookies.set(settings.session_cookie_name, token)

    me = (await client.get("/dashboard/me")).json()
    # The newest sign-in is what you're looking at...
    assert me["workspace"] == "Zeta"
    assert me["platform"] == "discord"
    # ...and the other is still there to switch back to.
    assert {w["name"] for w in me["workspaces"]} == {"Acme", "Zeta"}
    assert {w["platform"] for w in me["workspaces"]} == {"slack", "discord"}
    assert (await client.get(f"/dashboard/me?workspace={slack}")).json()["workspace"] == "Acme"


async def test_who_you_are_depends_on_which_workspace(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    settings: Settings,
) -> None:
    """One session, two identities: a Slack user id and a Discord one."""
    slack = await make_workspace(sessionmaker, team="T1", name="Acme", installed_by=ADMIN)
    guild = await make_workspace(
        sessionmaker, team="G1", name="Zeta", platform=Platform.DISCORD, installed_by="D1"
    )
    await sign_in(client, redis, settings, slack, user=ADMIN)
    token = await auth.sign_in_keeping_the_other(
        redis,
        sessionmaker,
        cookie=client.cookies.get(settings.session_cookie_name),
        workspace_ids=[guild],
        platform=Platform.DISCORD,
        external_user_id="D1",
        name="Dana",
        ttl_seconds=600,
    )
    client.cookies.set(settings.session_cookie_name, token)

    on_slack = (await client.get(f"/dashboard/me?workspace={slack}")).json()
    on_discord = (await client.get(f"/dashboard/me?workspace={guild}")).json()
    assert (on_slack["user_id"], on_slack["is_admin"]) == (ADMIN, True)
    assert (on_discord["user_id"], on_discord["is_admin"]) == ("D1", True)


async def test_signing_in_again_restates_that_platform_only(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    settings: Settings,
) -> None:
    """A second Discord sign-in replaces the Discord servers, not the Slack one."""
    slack = await make_workspace(sessionmaker, team="T1", name="Acme")
    left = await make_workspace(
        sessionmaker, team="G1", name="Zeta", platform=Platform.DISCORD, installed_by="D1"
    )
    joined = await make_workspace(
        sessionmaker, team="G2", name="Yota", platform=Platform.DISCORD, installed_by="D1"
    )
    await sign_in(client, redis, settings, slack, also=[left])

    token = await auth.sign_in_keeping_the_other(
        redis,
        sessionmaker,
        cookie=client.cookies.get(settings.session_cookie_name),
        workspace_ids=[joined],
        platform=Platform.DISCORD,
        external_user_id="D1",
        name="Dana",
        ttl_seconds=600,
    )
    session = await sessions.read(redis, token)
    assert session is not None
    # The server they left is gone; the Slack workspace is untouched.
    assert set(session.workspace_ids) == {joined, slack}
    assert not session.may_view(left)


async def test_finding_your_discord_servers_runs_on_postgres(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """The query itself, against a real database.

    It was written with a DISTINCT ordered by a column it didn't select,
    which SQLAlchemy builds happily and Postgres refuses — so the only place
    it could fail was in front of somebody signing in.
    """
    yes = await make_workspace(
        sessionmaker, team="G1", name="Zeta", platform=Platform.DISCORD, installed_by="D1"
    )
    also = await make_workspace(
        sessionmaker, team="G2", name="Alpha", platform=Platform.DISCORD, installed_by="D1"
    )
    # Remindly isn't installed here, and this one is Slack: neither counts.
    await make_workspace(
        sessionmaker,
        team="G3",
        name="Gone",
        platform=Platform.DISCORD,
        installed=False,
    )
    await make_workspace(sessionmaker, team="T9", name="Acme")

    found = await discord_auth._installed_guilds(sessionmaker, ["G1", "G2", "G3", "T9"])
    assert found == [also, yes]  # by name: Alpha, then Zeta
    assert await discord_auth._installed_guilds(sessionmaker, []) == []


async def test_installing_from_slack_signs_the_installer_in(
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Slack's Allow step already says who and where; asking them to sign in
    straight afterwards only adds Slack's "Accept and Continue" screen."""
    from types import SimpleNamespace

    from slack_bolt.response import BoltResponse
    from slack_sdk.web.async_client import AsyncWebClient

    from remindly_api.slack import app as slack_app

    workspace_id = await make_workspace(sessionmaker, team="T1")

    async def auth_test(self: AsyncWebClient, **_: Any) -> dict[str, str]:
        return {"user": "tej"}

    monkeypatch.setattr(AsyncWebClient, "auth_test", auth_test)

    async def bolt_success(args: Any) -> BoltResponse:
        return BoltResponse(status=200, body="ok", headers={"Set-Cookie": "state=; Max-Age=0"})

    args = SimpleNamespace(
        installation=SimpleNamespace(
            team_id="T1", enterprise_id=None, user_id="U1", user_token="xoxp-1", bot_token=None
        ),
        request=SimpleNamespace(headers={}),
        default=SimpleNamespace(success=bolt_success),
    )
    success = slack_app._signed_in_after_install(dash_settings, sessionmaker, redis)
    response = await success(args)  # type: ignore[arg-type]

    cookies = response.headers["set-cookie"]
    assert cookies[0] == "state=; Max-Age=0"  # Bolt's own cookie is kept
    ours = cookies[1]
    assert ours.startswith(f"{dash_settings.session_cookie_name}=")
    assert "httponly" in ours.lower()

    token = ours.split(";", 1)[0].split("=", 1)[1]
    session = await sessions.read(redis, token)
    assert session is not None
    assert session.workspace_id == workspace_id
    assert session.external_user_id == "U1" and session.name == "tej"
    await sessions.end(redis, token)


async def test_installing_somewhere_unrecorded_signs_nobody_in(
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
) -> None:
    from types import SimpleNamespace

    from slack_bolt.response import BoltResponse

    from remindly_api.slack import app as slack_app

    async def bolt_success(args: Any) -> BoltResponse:
        return BoltResponse(status=200, body="ok")

    args = SimpleNamespace(
        installation=SimpleNamespace(
            team_id="TNOWHERE", enterprise_id=None, user_id="U1", user_token=None, bot_token=None
        ),
        request=SimpleNamespace(headers={}),
        default=SimpleNamespace(success=bolt_success),
    )
    success = slack_app._signed_in_after_install(dash_settings, sessionmaker, redis)
    response = await success(args)  # type: ignore[arg-type]
    assert "set-cookie" not in response.headers


async def test_adding_remindly_to_discord_records_the_server_and_signs_you_in(
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    dash_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After "Delete everything" the bot is still in the server, so no join
    event comes: the API asks the bot over Redis, waits, then signs in."""
    from remindly_api.dashboard import discord_install
    from remindly_core.discord_links import RESYNC_CHANNEL

    dash_settings.discord_client_id = "123"
    dash_settings.discord_client_secret = SecretStr("s")
    asked: list[str] = []

    async def exchange(settings: Settings, code: str, *, redirect_to: str | None = None) -> dict:
        assert redirect_to == "https://api.example.test/install/discord/callback"
        return {"access_token": "t"}

    async def identity(token: str) -> tuple[str, str, list[str]]:
        return "D1", "tej", ["G1", "G2"]

    async def publish(channel: str, message: str) -> int:
        # Stands in for the bot: it hears the request and records the server.
        assert channel == RESYNC_CHANNEL
        asked.append(message)
        await make_workspace(
            sessionmaker, team=message, platform=Platform.DISCORD, installed_by="D1"
        )
        return 1

    monkeypatch.setattr(discord_install, "exchange", exchange)
    monkeypatch.setattr(discord_install, "identity", identity)
    monkeypatch.setattr(redis, "publish", publish)

    response = await discord_install.finish_install(
        dash_settings,
        sessionmaker,
        redis,
        callback_url="https://api.example.test/install/discord/callback",
        code="c",
        error=None,
        guild_id="G1",
        cookie=None,
    )

    assert asked == ["G1"]
    assert response.headers["location"].endswith("/connected?platform=discord")
    token = response.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
    session = await sessions.read(redis, token)
    assert session is not None and session.external_user_id == "D1"
    await sessions.end(redis, token)


async def test_a_discord_owner_is_the_servers_admin(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> None:
    """The bot records the owner as the installer, so Delete everything shows."""
    guild = await make_workspace(
        sessionmaker, team="G1", platform=Platform.DISCORD, installed_by="OWNER"
    )
    token = await sessions.start(
        redis,
        workspace_id=guild,
        platform=Platform.DISCORD,
        external_user_id="OWNER",
        name="owner",
        ttl_seconds=600,
    )
    client.cookies.set("remindly_session", token)
    me = (await client.get("/dashboard/me")).json()
    assert me["is_admin"] is True
    await sessions.end(redis, token)
