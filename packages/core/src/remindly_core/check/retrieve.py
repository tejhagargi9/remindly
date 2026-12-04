"""Step 4: find facts from the team's memory that relate to the draft (Discord: stored).

Four searches, merged with reciprocal rank fusion (RRF) and a recency decay:
- meaning: pgvector cosine search with the draft's embedding (when available);
- words: Postgres full-text search over fact statements;
- entities: facts about the same PR, or naming a service/person the draft names;
- channel: open questions, promises and deadlines from the same channel.

Superseded facts are never returned: only what's currently true.
"""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.check.classify import Entities
from remindly_core.models import (
    Channel,
    Fact,
    FactEmbedding,
    FactKind,
    Message,
    Platform,
    Workspace,
)

RRF_K = 60
PER_SEARCH = 20
# Facts lose half their weight every HALF_LIFE_DAYS (recent context matters more).
HALF_LIFE_DAYS = 30.0
# Draft (query) to fact (document) cosine distance with voyage-3.5-lite, measured:
# related 0.29-0.47, unrelated 0.48-0.65. Loose on purpose; the judge filters.
MAX_VECTOR_DISTANCE = 0.5
# A fact found ONLY by meaning must be closer than this; between this and
# MAX_VECTOR_DISTANCE it needs another search (words, entities, channel) to agree.
STRONG_VECTOR_DISTANCE = 0.45
CHANNEL_OPEN_DAYS = 14
CHANNEL_OPEN_KINDS = (FactKind.QUESTION, FactKind.PROMISE, FactKind.DEADLINE)

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")
_STOP = {
    "the", "and", "for", "with", "this", "that", "from", "have", "has", "was", "are", "will",
    "just", "about", "into", "they", "them", "their", "there", "what", "when", "where", "which",
    "your", "you", "our", "can", "could", "should", "would", "been", "also", "some", "any",
    "all", "not", "but", "now", "today", "please", "hey", "guys", "team",
}  # fmt: skip


@dataclass(frozen=True)
class Evidence:
    fact_id: uuid.UUID
    kind: FactKind
    statement: str
    author: str
    channel_name: str
    sent_at: datetime
    permalink: str | None
    score: float


def permalink(
    platform: Platform, guild: str, channel: str, thread: str | None, message: str
) -> str | None:
    if platform == Platform.DISCORD:
        return f"https://discord.com/channels/{guild}/{thread or channel}/{message}"
    return None


def keyword_query(draft: str) -> str | None:
    """An OR full-text query of the draft's meaningful words."""
    words = sorted({w.lower() for w in _WORD.findall(draft)} - _STOP)
    return " | ".join(words[:30]) or None


def _current(workspace_id: uuid.UUID) -> ColumnElement[bool]:
    return and_(Fact.workspace_id == workspace_id, Fact.superseded_by_id.is_(None))


async def _ids(session: AsyncSession, stmt: Select[Any]) -> list[uuid.UUID]:
    return list((await session.execute(stmt.limit(PER_SEARCH))).scalars())


async def retrieve(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    channel_external_id: str | None,
    draft: str,
    entities: Entities,
    vector: list[float] | None,
    limit: int,
    now: datetime | None = None,
) -> list[Evidence]:
    now = now or datetime.now(UTC)
    rankings: list[list[uuid.UUID]] = []

    vector_distance: dict[uuid.UUID, float] = {}
    if vector is not None:
        distance = FactEmbedding.embedding.cosine_distance(vector)
        rows = (
            await session.execute(
                select(Fact.id, distance)
                .join(FactEmbedding, FactEmbedding.fact_id == Fact.id)
                .where(_current(workspace_id), distance <= MAX_VECTOR_DISTANCE)
                .order_by(distance)
                .limit(PER_SEARCH)
            )
        ).all()
        vector_distance = {fact_id: float(d) for fact_id, d in rows}
        rankings.append([fact_id for fact_id, _ in rows])

    query = keyword_query(draft)
    if query:
        ts_query = func.to_tsquery("english", query)
        document = func.to_tsvector("english", Fact.statement)
        rankings.append(
            await _ids(
                session,
                select(Fact.id)
                .where(_current(workspace_id), document.op("@@")(ts_query))
                .order_by(func.ts_rank(document, ts_query).desc()),
            )
        )

    entity_conditions: list[Any] = [  # SQL expressions and raw text clauses
        # A service or person the fact names (3+ characters) appears in the draft
        # as a whole word ("Sam" must not match "same").
        text(
            "EXISTS (SELECT 1 FROM jsonb_array_elements_text("
            "coalesce(facts.entities->'services','[]') || coalesce(facts.entities->'people','[]')"
            ") AS v WHERE length(v) >= 3 AND lower(:draft) ~ ("
            r"'\m' || regexp_replace(lower(v), '([.^$*+?()\[\]{}|\\-])', '\\\1', 'g')"
            r" || '\M'))"
        ).bindparams(draft=draft)
    ]
    if entities.prs:
        entity_conditions.append(
            text(
                "EXISTS (SELECT 1 FROM jsonb_array_elements_text("
                "coalesce(facts.entities->'prs','[]')) AS p "
                "WHERE regexp_replace(p, '\\D', '', 'g') = ANY(:prs))"
            ).bindparams(prs=entities.prs)
        )
    rankings.append(
        await _ids(
            session,
            select(Fact.id)
            .join(Message, Message.id == Fact.source_message_id)
            .where(_current(workspace_id), or_(*entity_conditions))
            .order_by(Message.sent_at.desc()),
        )
    )

    if channel_external_id:
        rankings.append(
            await _ids(
                session,
                select(Fact.id)
                .join(Message, Message.id == Fact.source_message_id)
                .join(Channel, Channel.id == Message.channel_id)
                .where(
                    _current(workspace_id),
                    Channel.external_id == channel_external_id,
                    Fact.kind.in_(CHANNEL_OPEN_KINDS),
                    Message.sent_at >= now - timedelta(days=CHANNEL_OPEN_DAYS),
                )
                .order_by(Message.sent_at.desc()),
            )
        )

    scores: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for rank, fact_id in enumerate(ranking):
            scores[fact_id] = scores.get(fact_id, 0.0) + 1.0 / (RRF_K + rank + 1)
    other_searches = {f for ranking in rankings[1 if vector is not None else 0 :] for f in ranking}
    for fact_id, d in vector_distance.items():
        if fact_id not in other_searches and d > STRONG_VECTOR_DISTANCE:
            del scores[fact_id]  # only loosely similar, and nothing else agrees
    if not scores:
        return []

    rows = (
        await session.execute(
            select(
                Fact.id,
                Fact.kind,
                Fact.statement,
                Message.author_name,
                Message.sent_at,
                Message.external_id,
                Message.platform_thread_id,
                Channel.name,
                Channel.external_id,
                Workspace.platform,
                Workspace.external_id,
            )
            .join(Message, Message.id == Fact.source_message_id)
            .join(Channel, Channel.id == Message.channel_id)
            .join(Workspace, Workspace.id == Fact.workspace_id)
            .where(Fact.id.in_(list(scores)))
        )
    ).all()

    evidence = []
    for (
        fact_id, kind, statement, author, sent_at, message_ext, thread_ext,
        channel_name, channel_ext, platform, guild_ext,
    ) in rows:  # fmt: skip
        age_days = max(0.0, (now - sent_at).total_seconds() / 86400)
        decay = math.pow(0.5, age_days / HALF_LIFE_DAYS)
        evidence.append(
            Evidence(
                fact_id=fact_id,
                kind=kind,
                statement=statement,
                author=author,
                channel_name=channel_name,
                sent_at=sent_at,
                permalink=permalink(platform, guild_ext, channel_ext, thread_ext, message_ext),
                score=scores[fact_id] * decay,
            )
        )
    evidence.sort(key=lambda e: e.score, reverse=True)
    return evidence[:limit]
