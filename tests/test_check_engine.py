"""The whole check (remindly_core.check.engine) against the database, model faked."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_core import llm
from remindly_core.check import (
    CheckRequest,
    Evidence,
    EvidenceSourceError,
    WorkspaceNotFound,
    record_feedback,
    run_check,
)
from remindly_core.config import Settings
from remindly_core.ingest import MessageInfo, store_messages
from remindly_core.models import (
    EMBEDDING_DIMENSIONS,
    Check,
    Fact,
    FactEmbedding,
    FactKind,
    FeedbackAction,
    Message,
    Nudge,
    NudgeKind,
    Platform,
)
from remindly_core.workspaces import ChannelInfo, record_install, set_allowed_channels

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
LAUNCH_DRAFT = "Heads up everyone, launch is on Thursday so wrap up your tasks"


def vec(axis: int) -> list[float]:
    v = [0.0] * EMBEDDING_DIMENSIONS
    v[axis] = 1.0
    return v


class FakeModel:
    def __init__(self) -> None:
        self.answers: list[Any] = []  # dicts (JSON answers) or exceptions
        self.calls: list[dict[str, Any]] = []
        self.embed_calls = 0

    async def complete(self, settings: Settings, task: str, messages: Any, **kw: Any) -> Any:
        self.calls.append({"task": task, "prompt": messages[1]["content"], **kw})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return llm.Completion(json.dumps(answer), kw.get("model") or "fake", 100, 20, 0.0001)

    async def embed(self, settings: Settings, texts: list[str], input_type: Any = None) -> Any:
        self.embed_calls += 1
        return [vec(0) if "launch" in t.lower() else vec(1) for t in texts]


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(llm, "complete", fake.complete)
    monkeypatch.setattr(llm, "embed", fake.embed)
    return fake


async def _memory(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """A server with one current and one superseded launch decision."""
    async with sessionmaker() as session:
        ws = await record_install(
            session, platform=Platform.DISCORD, external_id="g1", name="Acme",
            channels=[ChannelInfo("c1", "general")],
        )  # fmt: skip
        channel = (await set_allowed_channels(session, ws, ["c1"])).allowed[0]
        await store_messages(
            session,
            channel,
            [
                MessageInfo(
                    "m1", "c1", "u1", "Dana", "launch is Thursday", NOW - timedelta(days=1)
                ),
                MessageInfo("m2", "c1", "u1", "Dana", "launch moved to Friday", NOW),
            ],
        )
        messages = {m.external_id: m for m in (await session.execute(select(Message))).scalars()}

        def fact(msg: str, statement: str) -> Fact:
            f = Fact(
                workspace_id=ws.id,
                source_message_id=messages[msg].id,
                kind=FactKind.DECISION,
                statement=statement,
                entities={"prs": [], "services": [], "people": ["Dana"], "dates": []},
                confidence=1.0,
                prompt_version="test",
            )
            session.add(f)
            return f

        old = fact("m1", "Launch is on Thursday 2026-12-10.")
        new = fact("m2", "The launch has been moved to Friday 2026-12-11.")
        await session.flush()
        old.superseded_by_id = new.id
        for f in (old, new):
            session.add(
                FactEmbedding(fact_id=f.id, workspace_id=ws.id, model="fake", embedding=vec(0))
            )
        await session.commit()


def request(draft: str, **kw: Any) -> CheckRequest:
    base: dict[str, Any] = {
        "platform": Platform.DISCORD,
        "workspace_external_id": "g1",
        "channel_external_id": "c1",
        "user_external_id": "u1",
        "draft": draft,
    }
    return CheckRequest(**{**base, **kw})


CONFLICT = {
    "nudges": [
        {
            "kind": "conflict",
            "text": "Dana moved the launch to Friday, Dec 11.",
            "insert_text": "",
            "evidence": ["E1"],
            "confidence": 0.95,
        }
    ]
}


async def test_conflict_with_current_memory_is_nudged_with_proof(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _memory(sessionmaker)
    model.answers.append(CONFLICT)

    result = await run_check(sessionmaker, settings, request(LAUNCH_DRAFT), now=NOW)

    assert result.status == "nudged"
    [nudge] = result.nudges
    assert nudge.kind == NudgeKind.CONFLICT
    [proof] = nudge.evidence
    assert proof.statement == "The launch has been moved to Friday 2026-12-11."
    assert proof.author == "Dana" and proof.channel == "general"
    assert proof.permalink == "https://discord.com/channels/g1/c1/m2"
    # Only the current fact reached the judge, never the superseded one.
    prompt = model.calls[0]["prompt"]
    assert "Friday" in prompt and "Thursday 2026-12-10" not in prompt
    assert "#general" in prompt


async def test_the_draft_is_never_stored(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _memory(sessionmaker)
    model.answers.append(CONFLICT)
    result = await run_check(sessionmaker, settings, request(LAUNCH_DRAFT), now=NOW)

    async with sessionmaker() as session:
        check = await session.get(Check, result.check_id)
        assert check is not None
        stored = json.dumps({c.name: str(getattr(check, c.key)) for c in Check.__table__.columns})
        assert "Thursday" not in stored and "wrap up" not in stored
        assert len(check.draft_hash) == 64
        nudge = (await session.execute(select(Nudge))).scalar_one()
        assert set(nudge.evidence[0]) == {"fact_id", "permalink"}  # pointers, not text


async def test_casual_drafts_are_skipped_without_any_model_call(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _memory(sessionmaker)
    result = await run_check(sessionmaker, settings, request("thanks everyone!"), now=NOW)
    assert (result.status, result.skip_reason) == ("skipped", "casual")
    assert model.calls == [] and model.embed_calls == 0


async def test_nothing_related_means_complete_without_the_judge(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _memory(sessionmaker)
    result = await run_check(
        sessionmaker, settings, request("Working on the onboarding email templates"), now=NOW
    )
    assert result.status == "complete" and result.nudges == []
    assert model.calls == []


async def test_falls_back_to_the_small_model_then_to_rules(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _memory(sessionmaker)
    draft = "Deployed the payments retry fix, shout if anything breaks"

    model.answers += [llm.LLMRateLimited("busy", 5), CONFLICT_FREE]
    first = await run_check(sessionmaker, settings, request(draft), now=NOW)
    assert first.fallback == "small_model"
    assert model.calls[1]["model"] == settings.llm_classify_model

    model.answers += [llm.LLMError("down"), llm.LLMError("down")]
    second = await run_check(sessionmaker, settings, request(draft + "."), now=NOW)
    assert second.fallback == "rules_only"
    assert [n.kind for n in second.nudges] == [NudgeKind.CHECKLIST]
    assert second.nudges[0].insert_text.startswith("Environment:")


CONFLICT_FREE: dict[str, Any] = {"nudges": []}


async def test_repeat_checks_use_the_cache(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    model: FakeModel,
) -> None:
    await _memory(sessionmaker)

    class FakeRedis:
        def __init__(self) -> None:
            self.data: dict[str, str] = {}

        async def get(self, key: str) -> str | None:
            return self.data.get(key)

        async def set(self, key: str, value: str, ex: int) -> None:
            self.data[key] = value

    redis: Any = FakeRedis()
    model.answers.append(CONFLICT)
    first = await run_check(sessionmaker, settings, request(LAUNCH_DRAFT), redis=redis, now=NOW)
    again = await run_check(
        sessionmaker,
        settings,
        request("  " + LAUNCH_DRAFT.upper()),
        redis=redis,
        now=NOW,
    )
    assert again.cached and again.check_id == first.check_id
    assert len(model.calls) == 1
    assert not any(LAUNCH_DRAFT in key or LAUNCH_DRAFT in v for key, v in redis.data.items())


async def test_sending_without_acting_does_not_silence_a_kind(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    """DISMISSED is "they sent anyway", which has too many innocent readings."""
    await _memory(sessionmaker)
    for i in range(5):
        model.answers.append(CONFLICT)
        result = await run_check(sessionmaker, settings, request(f"{LAUNCH_DRAFT} {i}"), now=NOW)
        assert await record_feedback(sessionmaker, result.nudges[0].id, FeedbackAction.DISMISSED)

    model.answers.append(CONFLICT)
    again = await run_check(sessionmaker, settings, request(f"{LAUNCH_DRAFT} again"), now=NOW)
    assert again.status == "nudged"


async def test_kinds_a_user_keeps_dismissing_go_quiet(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _memory(sessionmaker)
    for i in range(3):
        model.answers.append(CONFLICT)
        result = await run_check(sessionmaker, settings, request(f"{LAUNCH_DRAFT} {i}"), now=NOW)
        assert await record_feedback(sessionmaker, result.nudges[0].id, FeedbackAction.NOT_USEFUL)

    model.answers.append(CONFLICT)
    quiet = await run_check(sessionmaker, settings, request(f"{LAUNCH_DRAFT} again"), now=NOW)
    assert quiet.status == "complete"

    # Someone else still sees it.
    model.answers.append(CONFLICT)
    other = await run_check(
        sessionmaker, settings, request(LAUNCH_DRAFT, user_external_id="u2"), now=NOW
    )
    assert other.status == "nudged"


async def test_feedback_is_idempotent_and_needs_a_real_nudge(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    import uuid

    await _memory(sessionmaker)
    model.answers.append(CONFLICT)
    result = await run_check(sessionmaker, settings, request(LAUNCH_DRAFT), now=NOW)
    nudge_id = result.nudges[0].id
    assert await record_feedback(sessionmaker, nudge_id, FeedbackAction.ADDED)
    assert await record_feedback(sessionmaker, nudge_id, FeedbackAction.ADDED)
    assert not await record_feedback(sessionmaker, uuid.uuid4(), FeedbackAction.ADDED)


async def test_unknown_workspace(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    with pytest.raises(WorkspaceNotFound):
        await run_check(sessionmaker, settings, request(LAUNCH_DRAFT, workspace_external_id="x"))


# --- A live, per-person evidence source (Slack) -------------------------------


class LiveSource:
    """Stands in for Slack's live search: evidence that was never stored."""

    name = "fake_live"
    ephemeral = True
    needs_vector = False

    def __init__(self, *evidence: Evidence) -> None:
        self.evidence = list(evidence)
        self.queries: list[Any] = []

    async def find(self, query: Any) -> list[Evidence]:
        self.queries.append(query)
        return self.evidence


def live_evidence(statement: str = "Payments changes go to staging first.") -> Evidence:
    return Evidence(
        kind=FactKind.DECISION,
        statement=statement,
        author="Dana",
        channel_name="engineering",
        sent_at=NOW - timedelta(days=2),
        permalink="https://acme.slack.com/archives/C1/p1",
        score=1.0,
    )


async def _slack_workspace(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    async with sessionmaker() as session:
        await record_install(
            session, platform=Platform.SLACK, external_id="T1", name="Acme", channels=[]
        )
        await session.commit()


SLACK_DRAFT = "Deploying the payments retry fix straight to production now"
SLACK_NUDGE = {
    "nudges": [
        {
            "kind": "conflict",
            "text": "Dana said payments changes go to staging first.",
            "insert_text": "Staging first, then production.",
            "evidence": ["E1"],
            "confidence": 0.9,
        }
    ]
}


def slack_request(draft: str) -> CheckRequest:
    return CheckRequest(
        platform=Platform.SLACK,
        workspace_external_id="T1",
        channel_external_id="C1",
        channel_name="engineering",
        user_external_id="U1",
        draft=draft,
    )


async def test_a_live_source_is_used_instead_of_stored_memory(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _slack_workspace(sessionmaker)
    source = LiveSource(live_evidence())
    model.answers.append(SLACK_NUDGE)

    result = await run_check(
        sessionmaker, settings, slack_request(SLACK_DRAFT), source=source, now=NOW
    )

    assert result.status == "nudged"
    [nudge] = result.nudges
    # The person still sees the wording and the proof.
    assert nudge.text == "Dana said payments changes go to staging first."
    [proof] = nudge.evidence
    assert proof.permalink == "https://acme.slack.com/archives/C1/p1"
    assert "staging first" in model.calls[0]["prompt"]
    # No embedding call: the source does its own searching.
    assert model.embed_calls == 0
    assert len(source.queries) == 1


async def test_nothing_from_a_live_source_is_written_down(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _slack_workspace(sessionmaker)
    model.answers.append(SLACK_NUDGE)
    result = await run_check(
        sessionmaker,
        settings,
        slack_request(SLACK_DRAFT),
        source=LiveSource(live_evidence()),
        now=NOW,
    )

    async with sessionmaker() as session:
        nudge = (await session.execute(select(Nudge))).scalar_one()
        # The kind, the confidence and a permalink: enough for feedback and the
        # dashboard, and nothing that was said in Slack.
        assert nudge.kind == NudgeKind.CONFLICT and nudge.confidence == 0.9
        assert nudge.evidence == [{"permalink": "https://acme.slack.com/archives/C1/p1"}]
        assert nudge.text == "" and nudge.insert_text is None
        assert "staging" not in json.dumps(nudge.evidence)
    # Feedback still works, which is what the stored row is for.
    assert await record_feedback(sessionmaker, result.nudges[0].id, FeedbackAction.ADDED)


async def test_live_results_are_never_cached_for_the_next_person(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    """Two members see different things in Slack, so one person's check is theirs."""
    await _slack_workspace(sessionmaker)

    class FakeRedis:
        def __init__(self) -> None:
            self.data: dict[str, str] = {}

        async def get(self, key: str) -> str | None:
            return self.data.get(key)

        async def set(self, key: str, value: str, ex: int) -> None:
            self.data[key] = value

    redis: Any = FakeRedis()
    model.answers += [SLACK_NUDGE, SLACK_NUDGE]
    first = await run_check(
        sessionmaker,
        settings,
        slack_request(SLACK_DRAFT),
        source=LiveSource(live_evidence()),
        redis=redis,
        now=NOW,
    )
    again = await run_check(
        sessionmaker,
        settings,
        slack_request(SLACK_DRAFT),
        source=LiveSource(live_evidence()),
        redis=redis,
        now=NOW,
    )

    assert not again.cached and again.check_id != first.check_id
    assert len(model.calls) == 2
    assert redis.data == {}


async def test_a_live_source_that_finds_nothing_still_runs_the_checklist(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _slack_workspace(sessionmaker)
    model.answers.append(llm.LLMError("down"))
    model.answers.append(llm.LLMError("down"))

    result = await run_check(
        sessionmaker,
        settings,
        slack_request("Deploying the payments retry fix in a few minutes"),
        source=LiveSource(),
        now=NOW,
    )
    assert result.fallback == "rules_only"
    assert [n.kind for n in result.nudges] == [NudgeKind.CHECKLIST]


async def test_a_source_the_person_must_fix_is_not_hidden(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    await _slack_workspace(sessionmaker)

    class Unavailable(LiveSource):
        async def find(self, query: Any) -> list[Evidence]:
            raise EvidenceSourceError("missing_scope", "Reconnect Remindly.")

    with pytest.raises(EvidenceSourceError):
        await run_check(
            sessionmaker, settings, slack_request(SLACK_DRAFT), source=Unavailable(), now=NOW
        )
