"""Slack as a live evidence source: `assistant.search.context`.

A Slack check never reads stored messages, because there aren't any. It searches
Slack at the moment the person runs it, **with that person's own token**, so it
can only ever see what they can already see, and what it finds is used for the
one check and then dropped (`ephemeral`; see `remindly_core.check.evidence`).

What Slack's limits force on the design:

- At most `SLACK_SEARCH_MAX_QUERIES` calls per check (the docs ask for fewer
  than 10 per user request), and `limit` is capped at 20 results per call.
- A member gets about 10 calls a minute, so calls are paced per member and a
  check that runs out of budget degrades to its checklist rules instead of
  failing.
- Only public and private channels are searched. The DM scopes
  (`search:read.im`, `search:read.mpim`) are deliberately not requested, so
  asking for those channel types would only earn a `missing_scope`.

Results are merged across queries with the same reciprocal rank fusion and
recency decay the stored source uses, so nudges rank alike on both platforms.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_core import slack_installs
from remindly_core.check.classify import Entities
from remindly_core.check.evidence import Evidence, EvidenceQuery, EvidenceSourceError
from remindly_core.check.retrieve import HALF_LIFE_DAYS, RRF_K, meaningful_words
from remindly_core.config import Settings
from remindly_core.crypto import TokenCipher
from remindly_core.models import FactKind
from remindly_core.observability import get_logger
from remindly_core.slack_links import install_url

log = get_logger(__name__)

# Channels only, never DMs. `search:read.im` and `search:read.mpim` are not
# among Remindly's scopes, and tests/test_slack_links.py keeps it that way.
CHANNEL_TYPES = ("public_channel", "private_channel")
CONTENT_TYPES = ("messages",)
# Slack's own cap on one query, and ours on a result we hand the judge.
MAX_QUERY_CHARS = 300
MAX_STATEMENT_CHARS = 400
# A message this short ("+1", "ok") is never useful evidence.
MIN_STATEMENT_CHARS = 15

# Errors the person (or their admin) has to do something about. Everything else
# is treated as "the search didn't work this time" and the check carries on.
_RECONNECT = (
    "invalid_auth",
    "not_authed",
    "token_expired",
    "token_revoked",
    "account_inactive",
    "missing_scope",
    "not_allowed_token_type",
    "no_permission",
)
_WORKSPACE_FEATURE = (
    "feature_not_enabled",
    "assistant_search_context_disabled",
    "enterprise_is_restricted",
    "team_access_not_granted",
    "accesslimited",
)
_RESTRICTED = ("restricted_action", "access_denied")


class SlackSearchError(EvidenceSourceError):
    """The person's Slack search can't run until something changes."""


def _reconnect_error(code: str, settings: Settings) -> SlackSearchError:
    return SlackSearchError(
        code,
        "Remindly can't search Slack as you any more. "
        f"<{install_url(settings.public_api_url)}|Reconnect your account> and try again.",
    )


def _feature_error(code: str) -> SlackSearchError:
    return SlackSearchError(
        code,
        "Slack's search API isn't available for this workspace, so Remindly has "
        "nothing to check your draft against. An admin may need to enable it.",
    )


def _restricted_error(code: str) -> SlackSearchError:
    return SlackSearchError(
        code,
        "Slack won't let this account search, so Remindly has nothing to check "
        "your draft against. Guest accounts are usually the reason.",
    )


# --- Building the queries ----------------------------------------------------

_MENTION = re.compile(r"<@[UW][A-Z0-9]+(?:\|[^>]*)?>")
_CHANNEL_LINK = re.compile(r"<#[CG][A-Z0-9]+\|([^>]*)>")
_LINK = re.compile(r"<(https?://[^>|]+)(?:\|([^>]*))?>")
_EMOJI = re.compile(r":[a-z0-9_+-]{2,}:")


def plain_text(text: str) -> str:
    """Slack's markup, as a person reads it: no `<@U123>` or `<url|label>`."""
    text = _MENTION.sub("@someone", text)
    text = _CHANNEL_LINK.sub(r"#\1", text)
    text = _LINK.sub(lambda m: m.group(2) or m.group(1), text)
    text = _EMOJI.sub("", text)
    return " ".join(text.split())


def keywords(draft: str, count: int = 12) -> list[str]:
    """The draft's meaningful words, longest first (the specific ones)."""
    return sorted(meaningful_words(draft), key=lambda w: (-len(w), w))[:count]


def build_queries(draft: str, entities: Entities, max_queries: int) -> list[str]:
    """What to ask Slack, best query first.

    The draft itself is the strongest query, because the search is semantic. A
    second query of the concrete things the draft names (a PR, an issue key, its
    rarest words) catches what a paraphrase of the whole draft misses.
    """
    queries: list[str] = []
    text = plain_text(draft)[:MAX_QUERY_CHARS].strip()
    if text:
        queries.append(text)

    terms = [f"PR {pr}" for pr in entities.prs] + list(entities.issues)
    if not terms:
        terms = keywords(text)
    specific = " ".join(terms)[:MAX_QUERY_CHARS].strip()
    if specific and specific.lower() != text.lower():
        queries.append(specific)

    return queries[:max_queries]


# --- Reading one result ------------------------------------------------------

_QUESTION = re.compile(r"\?\s*$")
_PROMISE = re.compile(r"\b(?:i'?ll|we'?ll|i will|we will|i'?m going to|on it|i'?ll take)\b", re.I)
_DEADLINE = re.compile(
    r"\b(?:by (?:mon|tues|wednes|thurs|fri|satur|sun)day|by (?:today|tomorrow|eod|eow)|"
    r"deadline|due (?:on|by)?|before the (?:launch|release|demo)|ships? on)\b",
    re.I,
)
_DECISION = re.compile(
    r"\b(?:we(?:'?ve| have)? decided|let'?s go with|going with|agreed|final call|"
    r"we'?re not|instead of|the plan is)\b",
    re.I,
)
_REQUIREMENT = re.compile(
    r"\b(?:must|needs? to|has to|have to|required?|don'?t forget|make sure|should always)\b",
    re.I,
)
_PR = re.compile(r"\b(?:PR|MR|pull request|merge request)\b|github\.com/\S+/pull/", re.I)


def statement_kind(content: str) -> FactKind:
    """Roughly what kind of thing this message is.

    The stored path gets this from the extraction model; a live result has only
    its text, so these rules stand in. It is a label on the judge's prompt, not
    a decision, so being approximate is fine.
    """
    if _PR.search(content):
        return FactKind.PULL_REQUEST
    if _QUESTION.search(content):
        return FactKind.QUESTION
    if _DEADLINE.search(content):
        return FactKind.DEADLINE
    if _DECISION.search(content):
        return FactKind.DECISION
    if _PROMISE.search(content):
        return FactKind.PROMISE
    if _REQUIREMENT.search(content):
        return FactKind.REQUIREMENT
    return FactKind.OTHER


def _sent_at(message_ts: str | None) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(message_ts or ""), tz=UTC)
    except (TypeError, ValueError):
        return None


def to_evidence(result: dict[str, object], *, score: float) -> Evidence | None:
    """One search result as evidence, or None if it isn't usable."""
    content = plain_text(str(result.get("content") or ""))
    ts = result.get("message_ts")
    sent_at = _sent_at(str(ts) if ts is not None else None)
    if len(content) < MIN_STATEMENT_CHARS or sent_at is None:
        return None
    if len(content) > MAX_STATEMENT_CHARS:
        content = content[: MAX_STATEMENT_CHARS - 1].rstrip() + "…"

    author = str(result.get("author_name") or result.get("author_user_id") or "Someone")
    channel = str(result.get("channel_name") or result.get("channel_id") or "a channel")
    permalink = result.get("permalink")
    return Evidence(
        kind=statement_kind(content),
        statement=content,
        author=author,
        channel_name=channel,
        sent_at=sent_at,
        permalink=str(permalink) if permalink else None,
        score=score,
    )


# --- Pacing ------------------------------------------------------------------


class SearchBudget:
    """At most `per_minute` searches a minute for one member, counted in Redis.

    Slack limits a member to about ten calls a minute across every app, so this
    stays under that: going over would rate limit the person everywhere, not
    just in Remindly. A fixed window is enough; the point is to be polite, not
    exact. If Redis is unreachable the check goes ahead: pacing is a courtesy,
    and failing a check over it would be worse.
    """

    PREFIX = "slack:search:"

    def __init__(self, redis: Redis | None, per_minute: int) -> None:
        self._redis = redis
        self._per_minute = per_minute

    async def take(self, who: str, calls: int) -> int:
        """Reserve up to `calls` searches. Returns how many were allowed."""
        if self._redis is None or calls <= 0:
            return calls
        key = f"{self.PREFIX}{who}:{int(time.time() // 60)}"
        try:
            used = int(await self._redis.incrby(key, calls))
            if used <= calls:  # first reservation in this window
                await self._redis.expire(key, 120)
        except Exception as exc:
            log.warning("slack.search_budget_unavailable", error=str(exc))
            return calls
        over = used - self._per_minute
        if over <= 0:
            return calls
        allowed = max(0, calls - over)
        log.info("slack.search_budget_spent", who=who, allowed=allowed, requested=calls)
        return allowed


# --- The source --------------------------------------------------------------


@dataclass(frozen=True)
class _Outcome:
    results: list[dict[str, object]]
    error: SlackSearchError | None = None


class SlackLiveSource:
    """Slack's own search, as the person running the check."""

    name = "slack_live"
    # Nothing from Slack is stored, and these results are this person's alone.
    ephemeral = True
    # Slack's search is already semantic; embedding the draft would buy nothing
    # and cost an embedding call on every check.
    needs_vector = False

    def __init__(
        self,
        client: AsyncWebClient,
        settings: Settings,
        *,
        budget: SearchBudget | None = None,
        who: str = "unknown",
    ) -> None:
        self._client = client
        self._settings = settings
        self._budget = budget or SearchBudget(None, settings.slack_search_per_minute)
        self._who = who

    async def find(self, query: EvidenceQuery) -> list[Evidence]:
        queries = build_queries(
            query.draft, query.entities, self._settings.slack_search_max_queries
        )
        if not queries:
            return []
        allowed = await self._budget.take(self._who, len(queries))
        if allowed <= 0:
            # Out of budget this minute: the checklist rules still run.
            return []
        queries = queries[:allowed]

        after = None
        if self._settings.slack_search_days:
            oldest = query.now - timedelta(days=self._settings.slack_search_days)
            after = int(oldest.timestamp())
        outcomes = await asyncio.gather(*(self._search(q, after=after) for q in queries))

        if not any(o.results for o in outcomes):
            for outcome in outcomes:
                if outcome.error is not None:
                    raise outcome.error
            return []
        return self._merge([o.results for o in outcomes], now=query.now, limit=query.limit)

    async def _search(self, query: str, *, after: int | None) -> _Outcome:
        """One `assistant.search.context` call. Never raises for a bad minute."""
        try:
            response = await self._client.assistant_search_context(
                query=query,
                channel_types=list(CHANNEL_TYPES),
                content_types=list(CONTENT_TYPES),
                limit=self._settings.slack_search_limit,
                include_bots=False,
                sort="score",
                after=after,
            )
        except SlackApiError as exc:
            return _Outcome([], self._classify(exc))
        except Exception as exc:  # a timeout or a network blip: degrade quietly
            log.warning("slack.search_failed", error=str(exc))
            return _Outcome([])

        results = (response.get("results") or {}).get("messages") or []
        log.info("slack.search_done", results=len(results), who=self._who)
        return _Outcome([r for r in results if isinstance(r, dict)])

    def _classify(self, exc: SlackApiError) -> SlackSearchError | None:
        """An error the person must act on, or None to carry on without evidence."""
        code = str((exc.response or {}).get("error") or "unknown")
        if code in _RECONNECT:
            return _reconnect_error(code, self._settings)
        if code in _WORKSPACE_FEATURE:
            return _feature_error(code)
        if code in _RESTRICTED:
            return _restricted_error(code)
        # ratelimited, internal_error, service_unavailable, anything new:
        # a check is interactive and the checklist rules still work.
        log.warning("slack.search_degraded", code=code)
        return None

    def _merge(
        self, rankings: list[list[dict[str, object]]], *, now: datetime, limit: int
    ) -> list[Evidence]:
        """Reciprocal rank fusion across the queries, then a recency decay.

        Same shape as the stored source, so a nudge from Slack and a nudge from
        Discord are ranked by the same rules.
        """
        scores: dict[str, float] = {}
        seen: dict[str, Evidence] = {}
        for ranking in rankings:
            for rank, result in enumerate(ranking):
                evidence = to_evidence(result, score=0.0)
                if evidence is None:
                    continue
                ref = evidence.ref
                scores[ref] = scores.get(ref, 0.0) + 1.0 / (RRF_K + rank + 1)
                seen.setdefault(ref, evidence)

        merged: list[Evidence] = []
        for ref, evidence in seen.items():
            age_days = max(0.0, (now - evidence.sent_at).total_seconds() / 86400)
            decay = math.pow(0.5, age_days / HALF_LIFE_DAYS)
            merged.append(replace(evidence, score=scores[ref] * decay))
        merged.sort(key=lambda e: e.score, reverse=True)
        return merged[:limit]


# --- Building one for a member ----------------------------------------------


async def build_source(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    redis: Redis | None,
    *,
    user_id: str,
    team_id: str | None,
    enterprise_id: str | None = None,
    is_enterprise_install: bool = False,
) -> SlackLiveSource:
    """The live source for one member, from their stored token.

    Raises `SlackSearchError` when they haven't connected their account, or
    connected before Remindly needed a scope it now needs: a check can't run as
    them without it, and the message says how to fix it.
    """
    async with sessionmaker() as session:
        token = await slack_installs.find_user_token(
            session,
            cipher,
            user_id=user_id,
            team_id=team_id,
            enterprise_id=enterprise_id,
            is_enterprise_install=is_enterprise_install,
        )
    if token is None:
        raise SlackSearchError(
            "not_connected",
            "Connect your Slack account to use Remindly: "
            f"<{install_url(settings.public_api_url)}|Connect Remindly>.",
        )
    if token.missing_scopes:
        raise SlackSearchError(
            "missing_scope",
            f"Remindly needs one more permission from you ({', '.join(token.missing_scopes)}): "
            f"<{install_url(settings.public_api_url)}|Reconnect Remindly>.",
        )
    return source_for(
        settings,
        redis,
        token=token.token,
        who=f"{team_id or enterprise_id}:{user_id}",
    )


def source_for(
    settings: Settings,
    redis: Redis | None,
    *,
    token: str,
    who: str,
) -> SlackLiveSource:
    """A live source from a token already in hand (the Slack listeners have one)."""
    client = AsyncWebClient(
        token=token,
        timeout=max(1, round(settings.slack_search_timeout_seconds)),
    )
    return SlackLiveSource(
        client,
        settings,
        budget=SearchBudget(redis, settings.slack_search_per_minute),
        who=who,
    )


__all__ = [
    "CHANNEL_TYPES",
    "CONTENT_TYPES",
    "SearchBudget",
    "SlackLiveSource",
    "SlackSearchError",
    "build_queries",
    "build_source",
    "keywords",
    "plain_text",
    "source_for",
    "statement_kind",
    "to_evidence",
]
