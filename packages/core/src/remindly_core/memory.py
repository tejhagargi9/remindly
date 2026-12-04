"""Turning conversations into facts: extract, embed, supersede.

`process_thread()` is the whole step for one conversation. LLM calls happen
outside database transactions, so a slow provider never holds rows locked.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_core import llm
from remindly_core.config import Settings
from remindly_core.db import session_scope
from remindly_core.models import Fact, FactEmbedding, FactKind, Message, Thread
from remindly_core.observability import get_logger
from remindly_core.prompts import extract as extract_prompt
from remindly_core.prompts import supersede as supersede_prompt
from remindly_core.redact import redact

log = get_logger(__name__)

# Transcript limits, sized for an 8,000 tokens/minute budget: about 4,000
# tokens of conversation plus room for the answer.
MAX_TRANSCRIPT_CHARS = 14_000
MAX_MESSAGE_CHARS = 700
EXTRACT_MAX_TOKENS = 3000
SUPERSEDE_MAX_TOKENS = 1000

# Only facts that can go out of date are checked for superseding.
SUPERSEDABLE = {
    FactKind.DECISION,
    FactKind.DEADLINE,
    FactKind.REQUIREMENT,
    FactKind.PROMISE,
    FactKind.PULL_REQUEST,
}
SUPERSEDE_MAX_DISTANCE = 0.20  # cosine distance (Voyage): same topic ~0.05, unrelated ~0.3
SUPERSEDE_CANDIDATES = 5


@dataclass(frozen=True)
class ExtractedFact:
    kind: FactKind
    statement: str
    source_index: int
    entities: dict[str, list[str]]
    confidence: float


@dataclass(frozen=True)
class ThreadResult:
    facts: int
    superseded: int
    skipped: bool = False


def build_transcript(messages: list[Message]) -> tuple[str, list[Message]]:
    """Number the messages for the model. Keeps the newest messages that fit.

    Returns the transcript and the messages it includes, in order; the model's
    `source` numbers index into that list.
    """
    lines: list[str] = []
    included: list[Message] = []
    index_of = {m.external_id: i for i, m in enumerate(messages)}
    total = 0
    for m in reversed(messages):
        text = redact(m.content)
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[:MAX_MESSAGE_CHARS] + " […]"
        reply = ""
        if m.reply_to_external_id in index_of:
            reply = f" (replying to [{index_of[m.reply_to_external_id]}])"
        when = m.sent_at.strftime("%a %Y-%m-%d %H:%M")
        line = f"[{index_of[m.external_id]}] {when} {m.author_name}{reply}: {text}"
        if total + len(line) > MAX_TRANSCRIPT_CHARS and included:
            break
        lines.append(line)
        included.append(m)
        total += len(line) + 1
    lines.reverse()
    included.reverse()
    if len(included) < len(messages):
        lines.insert(0, f"(The {len(messages) - len(included)} earliest messages are not shown.)")
    return "\n".join(lines), included


def parse_facts(raw: str, message_count_by_index: dict[int, Message]) -> list[ExtractedFact]:
    """Validate the model's JSON. Drops individual bad facts instead of failing."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise llm.LLMError(f"Extraction returned invalid JSON: {exc}") from exc
    facts: list[ExtractedFact] = []
    for item in data.get("facts", []) if isinstance(data, dict) else []:
        try:
            kind = FactKind(item["kind"])
            statement = str(item["statement"]).strip()
            source = int(item["source"])
            confidence = float(item["confidence"])
            entities = {
                key: [str(v).strip() for v in item["entities"].get(key, []) if str(v).strip()]
                for key in ("prs", "services", "people", "dates")
            }
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if not statement or source not in message_count_by_index:
            continue
        facts.append(
            ExtractedFact(kind, statement[:1000], source, entities, min(max(confidence, 0.0), 1.0))
        )
    return facts


def calendar(start: datetime, days: int = 14) -> str:
    """Weekday names for the days after a conversation: models are unreliable at
    working out "Friday" -> a date on their own."""
    first = start.date()
    return ", ".join(f"{(first + timedelta(days=i)):%a %Y-%m-%d}" for i in range(days))


async def extract(
    settings: Settings, messages: list[Message]
) -> tuple[list[ExtractedFact], dict[int, Message]]:
    transcript, included = build_transcript(messages)
    transcript = f"Calendar: {calendar(included[0].sent_at)}\n\n{transcript}"
    by_index = {i: m for i, m in enumerate(messages) if m in included}
    completion = await llm.complete(
        settings,
        "extract",
        [
            {"role": "system", "content": extract_prompt.SYSTEM},
            {"role": "user", "content": transcript},
        ],
        max_tokens=EXTRACT_MAX_TOKENS,
        response_format=extract_prompt.response_format(),
        reasoning_effort="low",
        metadata={"prompt_version": extract_prompt.VERSION},
    )
    return parse_facts(completion.text, by_index), by_index


async def process_thread(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, thread_id: uuid.UUID
) -> ThreadResult:
    """Extract, store, embed and supersede facts for one conversation."""
    async with sessionmaker() as session:
        thread = await session.get(Thread, thread_id)
        if thread is None:
            return ThreadResult(0, 0, skipped=True)
        workspace_id = thread.workspace_id
        already_extracted = not thread.needs_extraction
        messages = list(
            (
                await session.execute(
                    select(Message).where(Message.thread_id == thread_id).order_by(Message.sent_at)
                )
            ).scalars()
        )
        seen_last_message_at = thread.last_message_at

    if already_extracted:
        # A retry may still need to finish embedding (no session held meanwhile).
        done = await finish_facts(sessionmaker, settings, workspace_id, thread_id)
        return ThreadResult(done.facts, done.superseded, skipped=True)

    if not messages:
        async with session_scope(sessionmaker) as session:
            await session.execute(delete(Thread).where(Thread.id == thread_id))
        return ThreadResult(0, 0)

    extracted, by_index = await extract(settings, messages)

    # Replace this conversation's facts with the fresh set.
    async with session_scope(sessionmaker) as session:
        still_there = {
            mid
            for mid in (
                await session.execute(
                    select(Message.id).where(Message.id.in_([m.id for m in by_index.values()]))
                )
            ).scalars()
        }
        await session.execute(delete(Fact).where(Fact.thread_id == thread_id))
        new_facts: list[Fact] = []
        for f in extracted:
            source = by_index[f.source_index]
            if source.id not in still_there:  # deleted while the model was thinking
                continue
            fact = Fact(
                workspace_id=workspace_id,
                thread_id=thread_id,
                source_message_id=source.id,
                kind=f.kind,
                statement=f.statement,
                entities=f.entities,
                confidence=f.confidence,
                prompt_version=extract_prompt.VERSION,
            )
            session.add(fact)
            new_facts.append(fact)
        await session.flush()
        # Clear the flag only if no newer message arrived meanwhile; otherwise
        # the conversation stays marked and is extracted again.
        await session.execute(
            update(Thread)
            .where(Thread.id == thread_id, Thread.last_message_at <= seen_last_message_at)
            .values(needs_extraction=False, extracted_at=datetime.now(seen_last_message_at.tzinfo))
        )
        extracted_count = len(new_facts)

    done = await finish_facts(sessionmaker, settings, workspace_id, thread_id)
    log.info(
        "memory.thread_processed",
        thread_id=str(thread_id),
        facts=extracted_count,
        superseded=done.superseded,
    )
    return ThreadResult(extracted_count, done.superseded)


async def finish_facts(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    workspace_id: uuid.UUID,
    thread_id: uuid.UUID,
) -> ThreadResult:
    """Embed the conversation's facts that have no embedding yet, superseding
    older facts first. A fact's embedding is saved only after its supersede
    check, so a failure part-way (e.g. a rate limit) is finished by the retry
    without extracting again."""
    async with sessionmaker() as session:
        rows = (
            await session.execute(
                select(Fact.id, Fact.kind, Fact.statement)
                .outerjoin(FactEmbedding, FactEmbedding.fact_id == Fact.id)
                .where(Fact.thread_id == thread_id, FactEmbedding.fact_id.is_(None))
                .order_by(Fact.created_at)
            )
        ).all()
    if not rows:
        return ThreadResult(0, 0)

    vectors = await llm.embed(settings, [statement for _, _, statement in rows], "document")
    superseded = 0
    for (fact_id, kind, statement), vector in zip(rows, vectors, strict=True):
        if kind in SUPERSEDABLE:
            superseded += await supersede(
                sessionmaker, settings, workspace_id, thread_id, fact_id, statement, vector
            )
        async with session_scope(sessionmaker) as session:
            if await session.get(Fact, fact_id) is None:
                continue  # re-extracted or deleted meanwhile
            session.add(
                FactEmbedding(
                    fact_id=fact_id,
                    workspace_id=workspace_id,
                    model=settings.embedding_model,
                    embedding=vector,
                )
            )
    return ThreadResult(len(rows), superseded)


async def supersede(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    workspace_id: uuid.UUID,
    thread_id: uuid.UUID,
    fact_id: uuid.UUID,
    statement: str,
    vector: list[float],
) -> int:
    """Link this fact with similar facts from other conversations:

    - older facts it replaces are marked superseded by it;
    - a newer fact that replaces it marks it superseded. Conversations aren't
      always processed in time order (backfill, retries), so the newer one may
      have been stored first.

    Returns how many facts were marked."""
    async with sessionmaker() as session:
        sent_at = (
            await session.execute(
                select(Message.sent_at)
                .join(Fact, Fact.source_message_id == Message.id)
                .where(Fact.id == fact_id)
            )
        ).scalar_one_or_none()
        if sent_at is None:
            return 0
        distance = FactEmbedding.embedding.cosine_distance(vector)
        rows = (
            await session.execute(
                select(Fact.id, Fact.statement, Message.sent_at)
                .join(FactEmbedding, FactEmbedding.fact_id == Fact.id)
                .join(Message, Message.id == Fact.source_message_id)
                .where(
                    FactEmbedding.workspace_id == workspace_id,
                    Fact.thread_id.is_distinct_from(thread_id),
                    Fact.superseded_by_id.is_(None),
                    Message.sent_at != sent_at,
                    distance <= SUPERSEDE_MAX_DISTANCE,
                )
                .order_by(distance)
                .limit(SUPERSEDE_CANDIDATES * 2)
            )
        ).all()
    older = [(i, t, at) for i, t, at in rows if at < sent_at][:SUPERSEDE_CANDIDATES]
    newer = sorted((r for r in rows if r[2] > sent_at), key=lambda r: r[2])

    marked = 0
    if older:
        replaced = await _judge(settings, statement, sent_at, [(t, at) for _, t, at in older])
        ids = [older[i][0] for i in replaced if 0 <= i < len(older)]
        if ids:
            async with session_scope(sessionmaker) as session:
                await session.execute(
                    update(Fact).where(Fact.id.in_(ids)).values(superseded_by_id=fact_id)
                )
            marked += len(ids)

    for newer_id, newer_text, newer_at in newer[:SUPERSEDE_CANDIDATES]:
        if 0 in await _judge(settings, newer_text, newer_at, [(statement, sent_at)]):
            async with session_scope(sessionmaker) as session:
                await session.execute(
                    update(Fact).where(Fact.id == fact_id).values(superseded_by_id=newer_id)
                )
            marked += 1
            break  # superseded once is enough
    return marked


async def _judge(
    settings: Settings, statement: str, sent_at: datetime, older: list[tuple[str, datetime]]
) -> set[int]:
    """Ask the judge model which of `older` the statement replaces (by index)."""
    listed = "\n".join(f"[{i}] ({at:%Y-%m-%d %H:%M}) {text}" for i, (text, at) in enumerate(older))
    completion = await llm.complete(
        settings,
        "judge",
        [
            {"role": "system", "content": supersede_prompt.SYSTEM},
            {
                "role": "user",
                "content": (
                    f"NEW ({sent_at:%Y-%m-%d %H:%M}): {redact(statement)}\n\n"
                    f"OLDER:\n{redact(listed)}"
                ),
            },
        ],
        max_tokens=SUPERSEDE_MAX_TOKENS,
        response_format=supersede_prompt.response_format(),
        reasoning_effort="low",
        metadata={"prompt_version": supersede_prompt.VERSION},
    )
    try:
        return {int(i) for i in json.loads(completion.text).get("replaces", [])}
    except (json.JSONDecodeError, TypeError, ValueError, AttributeError):
        log.warning("memory.supersede_bad_json", statement=statement[:80])
        return set()
