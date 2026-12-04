"""Facts from conversations: extract, embed, supersede (remindly_core.memory).

The model is faked: these tests check the pipeline around it, not its judgement
(that's what evals are for).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_core import llm, memory
from remindly_core.config import Settings
from remindly_core.conversations import group_channel
from remindly_core.ingest import MessageInfo, store_messages
from remindly_core.models import (
    EMBEDDING_DIMENSIONS,
    Fact,
    FactEmbedding,
    Message,
    Platform,
    Thread,
)
from remindly_core.prompts import extract as extract_prompt
from remindly_core.workspaces import ChannelInfo, record_install, set_allowed_channels

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def msg(i: int, content: str, *, minutes: float = 0, reply_to: str | None = None) -> Message:
    return Message(
        external_id=str(i),
        author_name="Dana",
        content=content,
        sent_at=T0 + timedelta(minutes=minutes),
        reply_to_external_id=reply_to,
    )


def test_transcript_numbers_messages_and_redacts() -> None:
    messages = [msg(1, "deploy at 5"), msg(2, "password: hunter2", minutes=1, reply_to="1")]
    text, included = memory.build_transcript(messages)
    assert included == messages
    lines = text.splitlines()
    assert lines[0].startswith("[0] Tue 2026-12-01 09:00 Dana: deploy at 5")
    assert "(replying to [0])" in lines[1]
    assert "hunter2" not in text


def test_calendar_names_the_days() -> None:
    assert memory.calendar(T0, days=4) == (
        "Tue 2026-12-01, Wed 2026-12-02, Thu 2026-12-03, Fri 2026-12-04"
    )


def test_long_conversations_keep_the_newest_messages() -> None:
    messages = [msg(i, "x" * 600, minutes=i) for i in range(60)]
    text, included = memory.build_transcript(messages)
    assert included[-1] is messages[-1]
    assert len(included) < 60
    assert text.startswith(f"(The {60 - len(included)} earliest messages are not shown.)")


def test_parse_facts_drops_bad_items() -> None:
    by_index = {0: msg(1, "a"), 1: msg(2, "b")}
    entities = {"prs": ["#412"], "services": [], "people": [], "dates": []}
    raw = json.dumps(
        {
            "facts": [
                {
                    "kind": "decision",
                    "statement": "Launch moved to Dec 18.",
                    "source": 1,
                    "entities": entities,
                    "confidence": 1.7,
                },
                {
                    "kind": "gossip",
                    "statement": "x",
                    "source": 0,
                    "entities": entities,
                    "confidence": 0.5,
                },
                {
                    "kind": "promise",
                    "statement": "y",
                    "source": 9,
                    "entities": entities,
                    "confidence": 0.5,
                },
                {
                    "kind": "question",
                    "statement": "  ",
                    "source": 0,
                    "entities": entities,
                    "confidence": 0.5,
                },
            ]
        }
    )
    facts = memory.parse_facts(raw, by_index)
    assert [f.statement for f in facts] == ["Launch moved to Dec 18."]
    assert facts[0].confidence == 1.0
    assert facts[0].entities["prs"] == ["#412"]


def test_parse_facts_rejects_non_json() -> None:
    with pytest.raises(llm.LLMError):
        memory.parse_facts("not json", {})


# --- Full pipeline with a fake model ------------------------------------------

ENTITIES: dict[str, list[str]] = {"prs": [], "services": [], "people": [], "dates": []}


class FakeModel:
    """Answers extraction with queued facts and supersede with queued indexes."""

    def __init__(self) -> None:
        self.facts: list[list[dict[str, Any]]] = []
        self.replaces: list[list[int]] = []
        self.calls: list[str] = []

    async def complete(self, settings: Settings, task: str, messages: Any, **_: Any) -> Any:
        self.calls.append(task)
        body: dict[str, Any] = (
            {"facts": self.facts.pop(0)}
            if task == "extract"
            else {"replaces": self.replaces.pop(0)}
        )
        return llm.Completion(json.dumps(body), "fake", 10, 10, None)

    async def embed(
        self, settings: Settings, texts: list[str], input_type: str | None = None
    ) -> list[list[float]]:
        # Facts about "launch" point the same way; everything else elsewhere.
        def vector(text: str) -> list[float]:
            v = [0.0] * EMBEDDING_DIMENSIONS
            v[0 if "launch" in text.lower() else 1] = 1.0
            return v

        return [vector(t) for t in texts]


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(llm, "complete", fake.complete)
    monkeypatch.setattr(llm, "embed", fake.embed)
    return fake


async def _conversations(
    sessionmaker: async_sessionmaker[AsyncSession], batches: list[list[tuple[str, str, float]]]
) -> list[Thread]:
    """Store each batch as its own conversation (hours apart); return the threads."""
    async with sessionmaker() as session:
        ws = await record_install(
            session,
            platform=Platform.DISCORD,
            external_id="g1",
            name="Acme",
            channels=[ChannelInfo("c1", "launch")],
        )
        channel = (await set_allowed_channels(session, ws, ["c1"])).allowed[0]
        for batch in batches:
            await store_messages(
                session,
                channel,
                [
                    MessageInfo(ext, "c1", "u1", "Dana", text, T0 + timedelta(hours=hours))
                    for ext, text, hours in batch
                ],
            )
        await group_channel(session, channel, gap=timedelta(minutes=30), max_size=50)
        await session.commit()
        threads = list(
            (await session.execute(select(Thread).order_by(Thread.started_at))).scalars()
        )
    return threads


def fact(kind: str, statement: str, source: int = 0) -> dict[str, Any]:
    return {
        "kind": kind,
        "statement": statement,
        "source": source,
        "entities": ENTITIES,
        "confidence": 0.9,
    }


@pytest.mark.integration
async def test_process_thread_stores_facts_with_proof_and_embeddings(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    [thread] = await _conversations(
        sessionmaker, [[("1", "launch is on the 12th", 0), ("2", "ok", 0.01)]]
    )
    model.facts.append([fact("decision", "Launch is on Dec 12.", source=0)])

    result = await memory.process_thread(sessionmaker, settings, thread.id)

    assert (result.facts, result.superseded) == (1, 0)
    async with sessionmaker() as session:
        stored = (await session.execute(select(Fact))).scalar_one()
        source = await session.get(Message, stored.source_message_id)
        assert source is not None and source.external_id == "1"
        assert stored.prompt_version == extract_prompt.VERSION
        assert (await session.execute(select(FactEmbedding))).scalar_one().fact_id == stored.id
        refreshed = await session.get(Thread, thread.id)
        assert refreshed is not None and not refreshed.needs_extraction
    # Nothing similar existed, so no supersede call was needed.
    assert model.calls == ["extract"]


@pytest.mark.integration
async def test_newer_decisions_supersede_older_ones(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    old, new = await _conversations(
        sessionmaker,
        [[("1", "launch is on the 12th", 0)], [("2", "launch moved to the 18th", 5)]],
    )
    model.facts.append([fact("decision", "Launch is on Dec 12.")])
    await memory.process_thread(sessionmaker, settings, old.id)
    model.facts.append([fact("decision", "Launch moved to Dec 18.")])
    model.replaces.append([0])

    result = await memory.process_thread(sessionmaker, settings, new.id)

    assert result.superseded == 1
    async with sessionmaker() as session:
        facts = {f.statement: f for f in (await session.execute(select(Fact))).scalars()}
    assert facts["Launch is on Dec 12."].superseded_by_id == facts["Launch moved to Dec 18."].id
    assert facts["Launch moved to Dec 18."].superseded_by_id is None


@pytest.mark.integration
async def test_reextraction_replaces_a_conversations_facts(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    [thread] = await _conversations(sessionmaker, [[("1", "PR 412 needs review", 0)]])
    model.facts.append([fact("pull_request", "PR #412 needs review.")])
    await memory.process_thread(sessionmaker, settings, thread.id)

    async with sessionmaker() as session:
        row = await session.get(Thread, thread.id)
        assert row is not None
        row.needs_extraction = True  # e.g. the message was edited
        await session.commit()
    model.facts.append([])  # edited into small talk: no facts any more
    result = await memory.process_thread(sessionmaker, settings, thread.id)

    assert result.facts == 0
    async with sessionmaker() as session:
        assert (await session.execute(select(Fact))).first() is None
        assert (await session.execute(select(FactEmbedding))).first() is None


@pytest.mark.integration
async def test_threads_already_extracted_are_skipped(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    [thread] = await _conversations(sessionmaker, [[("1", "hi", 0)]])
    model.facts.append([])
    await memory.process_thread(sessionmaker, settings, thread.id)
    result = await memory.process_thread(sessionmaker, settings, thread.id)
    assert result.skipped and model.calls == ["extract"]


@pytest.mark.integration
async def test_a_failed_embedding_is_finished_by_the_retry_without_reextracting(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    model: FakeModel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    [thread] = await _conversations(sessionmaker, [[("1", "PR 412 needs review", 0)]])
    model.facts.append([fact("pull_request", "PR #412 needs review.")])

    async def limited(*_: Any, **__: Any) -> Any:
        raise llm.LLMRateLimited("3 RPM", retry_after=20)

    monkeypatch.setattr(llm, "embed", limited)
    with pytest.raises(llm.LLMRateLimited):
        await memory.process_thread(sessionmaker, settings, thread.id)

    monkeypatch.setattr(llm, "embed", model.embed)
    result = await memory.process_thread(sessionmaker, settings, thread.id)

    assert model.calls == ["extract"]  # the model was not asked again
    assert result.skipped and result.facts == 1
    async with sessionmaker() as session:
        assert (await session.execute(select(FactEmbedding))).scalar_one() is not None


@pytest.mark.integration
async def test_superseding_works_when_the_newer_conversation_is_processed_first(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeModel
) -> None:
    """Backfill and retries don't process conversations in time order."""
    old, new = await _conversations(
        sessionmaker,
        [[("1", "launch is on Thursday", 0)], [("2", "launch moved to Friday", 5)]],
    )
    model.facts.append([fact("decision", "Launch moved to Dec 11.")])
    await memory.process_thread(sessionmaker, settings, new.id)  # newer first
    model.facts.append([fact("decision", "Launch is on Dec 10.")])
    model.replaces.append([0])  # judge: the newer fact replaces this one

    result = await memory.process_thread(sessionmaker, settings, old.id)

    assert result.superseded == 1
    async with sessionmaker() as session:
        facts = {f.statement: f for f in (await session.execute(select(Fact))).scalars()}
    assert facts["Launch is on Dec 10."].superseded_by_id == facts["Launch moved to Dec 11."].id
    assert facts["Launch moved to Dec 11."].superseded_by_id is None
