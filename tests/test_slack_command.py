"""The Slack `/remindly` reply, and the Slack path through /internal/check."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
import pytest
from asgi_lifespan import LifespanManager
from pydantic import SecretStr

from remindly_api.main import create_app
from remindly_api.slack.app import USAGE, render
from remindly_core.check import CheckResult, EvidenceOut, NudgeOut
from remindly_core.config import Settings
from remindly_core.crypto import generate_key
from remindly_core.models import NudgeKind

PROOF = EvidenceOut(
    kind="decision",
    statement="Payments changes go to staging first.",
    author="Dana",
    channel="engineering",
    sent_at=datetime(2026, 12, 5, 9, 30, tzinfo=UTC),
    permalink="https://acme.slack.com/archives/C1/p1",
)


def nudge(
    kind: NudgeKind,
    text: str,
    insert: str = "",
    evidence: list[EvidenceOut] | None = None,
) -> NudgeOut:
    return NudgeOut(
        id=uuid.uuid4(),
        kind=kind,
        text=text,
        insert_text=insert,
        confidence=0.9,
        evidence=evidence if evidence is not None else [PROOF],
    )


def result(status: str = "nudged", nudges: list[NudgeOut] | None = None) -> CheckResult:
    return CheckResult(
        check_id=uuid.uuid4(),
        status=status,
        message_type="deploy_notice",
        nudges=nudges or [],
        latency_ms=900,
    )


# --- The reply ---------------------------------------------------------------


def test_a_nudge_shows_its_wording_its_source_and_a_link() -> None:
    text = render(result(nudges=[nudge(NudgeKind.CONFLICT, "Staging comes first.")]))
    assert "*Conflicts with* — Staging comes first." in text
    assert "_Dana in #engineering, 5 Dec_" in text
    assert "<https://acme.slack.com/archives/C1/p1|jump to message>" in text
    # The promise on the privacy page, repeated where it matters.
    assert "Nothing from Slack was stored" in text


def test_a_suggestion_is_offered_as_text_to_copy() -> None:
    text = render(
        result(
            nudges=[
                nudge(
                    NudgeKind.CHECKLIST,
                    "Which environment?",
                    "Environment: <staging/production>",
                    evidence=[EvidenceOut(kind="checklist", statement="Which environment?")],
                )
            ]
        )
    )
    assert "`Environment: <staging/production>`" in text
    assert "_Remindly checklist_" in text


def test_a_clean_draft_says_so() -> None:
    assert "Nothing missing" in render(result(status="complete"))


def test_a_casual_draft_is_not_called_clean() -> None:
    text = render(result(status="skipped"))
    assert "too short" in text and "Nothing missing" not in text


def test_only_the_first_sources_are_listed() -> None:
    many = [PROOF.model_copy(update={"author": f"Dev {i}"}) for i in range(5)]
    text = render(result(nudges=[nudge(NudgeKind.MISSING_CONTEXT, "Migration first.", "", many)]))
    assert "Dev 0" in text and "Dev 1" in text and "Dev 2" not in text


def test_the_command_explains_itself_when_sent_empty() -> None:
    assert "/remindly" in USAGE


# --- /internal/check, the Slack way -----------------------------------------


def _slack_settings(database_url: str) -> Settings:
    return Settings(
        environment="test",
        _env_file=None,
        slack_client_id="123.456",
        slack_client_secret=SecretStr("client-secret"),
        slack_signing_secret=SecretStr("signing-secret"),
        token_encryption_key=SecretStr(generate_key()),
        database_url=database_url,
    )


SLACK_CHECK = {
    "platform": "slack",
    "workspace_external_id": "T1",
    "channel_external_id": "C1",
    "user_external_id": "U1",
    "draft": "Deploying the payments retry fix straight to production now",
}


@pytest.mark.integration
async def test_a_member_who_has_not_connected_is_asked_to(migrated_db: str) -> None:
    """409, with the install link: the check can't run as someone with no token."""
    app = create_app(_slack_settings(migrated_db))
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/internal/check", json=SLACK_CHECK)
    assert response.status_code == 409
    assert "/slack/install" in response.json()["detail"]


@pytest.mark.integration
async def test_a_slack_check_without_slack_configured_is_unavailable(migrated_db: str) -> None:
    settings = Settings(environment="test", _env_file=None, database_url=migrated_db)
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/internal/check", json=SLACK_CHECK)
    assert response.status_code == 503
