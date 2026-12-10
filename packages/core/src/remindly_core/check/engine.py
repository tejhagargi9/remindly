"""The check engine: is anything important missing from this draft?

    skip casual -> classify -> entities -> find evidence -> rules -> judge -> rank

`run_check()` is called by the Discord bot directly and by the API's
/internal/check endpoint (which the Slack app goes through). The draft is never
stored: a check row keeps a keyed hash of it, plus the nudges that were shown.

Where the evidence comes from is the caller's choice, because it differs by
platform: Discord searches stored memory, Slack searches Slack live as the
person running the check. Pass an `EvidenceSource` (see check/evidence.py) or
let the engine default to stored memory. A source that is `ephemeral` turns off
the result cache and stops nudge text being written down; the engine enforces
that here, in one place.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_core import llm
from remindly_core.check import classify, judge, rules
from remindly_core.check.evidence import EvidenceQuery, EvidenceSource
from remindly_core.check.retrieve import StoredSource
from remindly_core.config import Settings
from remindly_core.db import session_scope
from remindly_core.models import (
    Channel,
    Check,
    Feedback,
    FeedbackAction,
    Nudge,
    NudgeKind,
    Platform,
    Workspace,
)
from remindly_core.observability import get_logger
from remindly_core.prompts import check as check_prompt

log = get_logger(__name__)

MAX_DRAFT_CHARS = 4000
# A user who dismissed a kind of nudge this many times (and never added one)
# in the last QUIET_DAYS doesn't see that kind any more.
QUIET_AFTER_DISMISSALS = 3
QUIET_DAYS = 30


class WorkspaceNotFound(Exception):
    """Remindly isn't installed in this workspace."""


class CheckRequest(BaseModel):
    platform: Platform
    workspace_external_id: str
    channel_external_id: str | None = None
    channel_name: str | None = None
    user_external_id: str
    draft: str = Field(max_length=MAX_DRAFT_CHARS)
    has_attachments: bool = False


class EvidenceOut(BaseModel):
    kind: str  # fact kind, or "checklist"
    statement: str
    author: str | None = None
    channel: str | None = None
    sent_at: datetime | None = None
    permalink: str | None = None


class NudgeOut(BaseModel):
    id: uuid.UUID
    kind: NudgeKind
    text: str
    insert_text: str
    confidence: float
    evidence: list[EvidenceOut]


class CheckResult(BaseModel):
    check_id: uuid.UUID
    status: Literal["skipped", "complete", "nudged"]
    skip_reason: str | None = None
    message_type: str
    nudges: list[NudgeOut] = Field(default_factory=list)
    latency_ms: int
    cached: bool = False
    fallback: str | None = None


def draft_hash(settings: Settings, request: CheckRequest) -> str:
    """Keyed hash of the draft and where it's posted: lets us recognise a repeat
    (for the cache) without storing or being able to recover the text."""
    key = (
        settings.token_encryption_key.get_secret_value()
        if settings.token_encryption_key
        else "remindly-dev-only"
    ).encode()
    payload = "\x1f".join(
        [
            request.platform.value,
            request.workspace_external_id,
            request.channel_external_id or "",
            classify.normalize(request.draft).lower(),
            "1" if request.has_attachments else "0",
        ]
    )
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


async def quiet_kinds(session: AsyncSession, workspace_id: uuid.UUID, user: str) -> set[NudgeKind]:
    """Kinds of nudge this user keeps telling us are not useful.

    Only what they said outright. DISMISSED is the weak signal of sending
    without acting on a nudge, which happens for all sorts of reasons — they
    fixed it another way, or it simply didn't apply this once. Going quiet
    about a whole kind of nudge needs better evidence than that.
    """
    since = datetime.now(UTC) - timedelta(days=QUIET_DAYS)
    negative = func.count().filter(Feedback.action == FeedbackAction.NOT_USEFUL)
    positive = func.count().filter(
        Feedback.action.in_([FeedbackAction.ADDED, FeedbackAction.USEFUL])
    )
    rows = (
        await session.execute(
            select(Nudge.kind, negative, positive)
            .join(Feedback, Feedback.nudge_id == Nudge.id)
            .join(Check, Check.id == Nudge.check_id)
            .where(
                Check.workspace_id == workspace_id,
                Check.user_external_id == user,
                Feedback.created_at >= since,
            )
            .group_by(Nudge.kind)
        )
    ).all()
    return {kind for kind, neg, pos in rows if neg >= QUIET_AFTER_DISMISSALS and pos == 0}


def _evidence_out(candidate: judge.Candidate) -> list[EvidenceOut]:
    out = [
        EvidenceOut(
            kind=e.kind.value,
            statement=e.statement,
            author=e.author,
            channel=e.channel_name,
            sent_at=e.sent_at,
            permalink=e.permalink,
        )
        for e in candidate.evidence
    ]
    out += [EvidenceOut(kind="checklist", statement=g.text) for g in candidate.gaps]
    return out


async def _cached(redis: Redis | None, key: str) -> CheckResult | None:
    if redis is None:
        return None
    try:
        raw = await redis.get(key)
    except Exception as exc:  # the cache is optional; never fail a check over it
        log.warning("check.cache_unavailable", error=str(exc))
        return None
    if raw is None:
        return None
    result = CheckResult.model_validate_json(raw)
    result.cached = True
    return result


async def _cache(redis: Redis | None, key: str, result: CheckResult, seconds: int) -> None:
    if redis is None or seconds <= 0:
        return
    try:
        await redis.set(key, result.model_dump_json(), ex=seconds)
    except Exception as exc:
        log.warning("check.cache_unavailable", error=str(exc))


async def run_check(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    request: CheckRequest,
    *,
    source: EvidenceSource | None = None,
    redis: Redis | None = None,
    now: datetime | None = None,
) -> CheckResult:
    """Run one check. `source` defaults to the workspace's stored memory.

    Raises `WorkspaceNotFound` if Remindly isn't installed, and whatever
    `EvidenceSourceError` the source raises when the person has to act (a Slack
    permission, for instance) rather than hiding it as "nothing found".
    """
    started = time.perf_counter()
    now = now or datetime.now(UTC)
    digest = draft_hash(settings, request)
    cache_key = f"check:{digest}"

    async with sessionmaker() as session:
        workspace = (
            await session.execute(
                select(Workspace).where(
                    Workspace.platform == request.platform,
                    Workspace.external_id == request.workspace_external_id,
                )
            )
        ).scalar_one_or_none()
        if workspace is None:
            raise WorkspaceNotFound(request.workspace_external_id)
        workspace_id = workspace.id
        channel_name = request.channel_name
        if channel_name is None and request.channel_external_id:
            channel_name = (
                await session.execute(
                    select(Channel.name).where(
                        Channel.workspace_id == workspace_id,
                        Channel.external_id == request.channel_external_id,
                    )
                )
            ).scalar_one_or_none()

    source = source or StoredSource(sessionmaker, workspace_id)

    entities = classify.find_entities(request.draft)
    message_type = classify.message_type(request.draft)
    reason = classify.skip_reason(request.draft, entities)

    async def save(
        status: str,
        candidates: list[judge.Candidate],
        outcome: judge.JudgeOutcome | None = None,
    ) -> CheckResult:
        latency_ms = int((time.perf_counter() - started) * 1000)
        async with session_scope(sessionmaker) as session:
            check = Check(
                workspace_id=workspace_id,
                user_external_id=request.user_external_id,
                channel_external_id=request.channel_external_id,
                draft_hash=digest,
                status=status,
                message_type=message_type,
                latency_ms=latency_ms,
                input_tokens=outcome.input_tokens if outcome else 0,
                output_tokens=outcome.output_tokens if outcome else 0,
                cost_usd=outcome.cost_usd if outcome else None,
                prompt_version=check_prompt.VERSION if outcome and outcome.model else None,
            )
            session.add(check)
            await session.flush()
            nudges_out: list[NudgeOut] = []
            for c in candidates:
                nudge = Nudge(
                    check_id=check.id,
                    kind=c.kind,
                    # A nudge's wording paraphrases the evidence behind it. With
                    # an ephemeral source that evidence was never stored, so the
                    # wording isn't either: the row keeps the kind, the
                    # confidence and the permalinks, which is all the feedback
                    # loop and the dashboard need.
                    text="" if source.ephemeral else c.text,
                    insert_text=None if source.ephemeral else (c.insert_text or None),
                    # Pointers only: a stored statement lives in facts (and goes
                    # when they do), a live one was never ours to keep.
                    evidence=[e.pointer() for e in c.evidence]
                    + [{"checklist": g.field} for g in c.gaps],
                    confidence=c.confidence,
                )
                session.add(nudge)
                await session.flush()
                nudges_out.append(
                    NudgeOut(
                        id=nudge.id,
                        kind=c.kind,
                        text=c.text,
                        insert_text=c.insert_text,
                        confidence=c.confidence,
                        evidence=_evidence_out(c),
                    )
                )
            check_id = check.id
        result = CheckResult(
            check_id=check_id,
            status=status,
            skip_reason=reason,
            message_type=message_type,
            nudges=nudges_out,
            latency_ms=latency_ms,
            fallback=outcome.fallback if outcome else None,
        )
        log.info(
            "check.done",
            status=status,
            source=source.name,
            message_type=message_type,
            nudges=len(nudges_out),
            latency_ms=latency_ms,
            fallback=result.fallback,
        )
        return result

    if reason is not None:
        return await save("skipped", [])

    # An ephemeral source searches as the person asking, so its results are
    # theirs alone and a cache keyed by the draft would hand them to the next
    # person. See check/evidence.py.
    cacheable = not source.ephemeral
    if cacheable:
        cached = await _cached(redis, cache_key)
        if cached is not None:
            cached.latency_ms = int((time.perf_counter() - started) * 1000)
            return cached

    gaps = rules.find_gaps(
        request.draft, message_type, entities, has_attachments=request.has_attachments
    )

    vector: list[float] | None = None
    if source.needs_vector:
        try:
            [vector] = await llm.embed(settings, [classify.normalize(request.draft)], "query")
        except llm.LLMError as exc:
            # Keyword, entity and channel searches still work without it.
            log.warning("check.embed_failed", error=str(exc))

    evidence = await source.find(
        EvidenceQuery(
            draft=request.draft,
            entities=entities,
            vector=vector,
            channel_external_id=request.channel_external_id,
            limit=settings.check_max_evidence,
            now=now,
        )
    )
    async with sessionmaker() as session:
        muted = await quiet_kinds(session, workspace_id, request.user_external_id)

    if not evidence and not gaps:
        result = await save("complete", [])  # nothing to compare against: no model call
    else:
        outcome = await judge.judge(
            settings,
            request.draft,
            channel_name=channel_name,
            message_type=message_type,
            evidence=evidence,
            gaps=gaps,
            now=now,
        )
        kept = judge.rank(
            outcome.candidates,
            threshold=settings.check_confidence_threshold,
            max_nudges=settings.check_max_nudges,
            quiet_kinds=muted,
        )
        result = await save("nudged" if kept else "complete", kept, outcome)

    if cacheable and result.fallback is None:  # don't cache degraded answers
        await _cache(redis, cache_key, result, settings.check_cache_seconds)
    return result


async def record_feedback(
    sessionmaker: async_sessionmaker[AsyncSession],
    nudge_id: uuid.UUID,
    action: FeedbackAction,
) -> bool:
    """Store what the user did with a nudge. False if the nudge doesn't exist.
    Repeating the same action is a no-op."""
    async with session_scope(sessionmaker) as session:
        if await session.get(Nudge, nudge_id) is None:
            return False
        await session.execute(
            insert(Feedback)
            .values(nudge_id=nudge_id, action=action)
            .on_conflict_do_nothing(index_elements=["nudge_id", "action"])
        )
    return True


__all__ = [
    "CheckRequest",
    "CheckResult",
    "EvidenceOut",
    "NudgeOut",
    "WorkspaceNotFound",
    "record_feedback",
    "run_check",
]
