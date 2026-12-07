"""Slack's live search as a check's evidence source (remindly_api.slack.search)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from slack_sdk.errors import SlackApiError

from remindly_api.slack import search
from remindly_api.slack.search import (
    CHANNEL_TYPES,
    SearchBudget,
    SlackLiveSource,
    SlackSearchError,
    build_queries,
    plain_text,
    statement_kind,
    to_evidence,
)
from remindly_core.check.classify import Entities, find_entities
from remindly_core.check.evidence import EvidenceQuery
from remindly_core.config import Settings
from remindly_core.models import FactKind
from remindly_core.slack_links import USER_SCOPES

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
DRAFT = "Deploying the payments retry fix from PR #412 to production in ten minutes"


def ts(when: datetime) -> str:
    return f"{when.timestamp():.6f}"


def message(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "author_user_id": "U1",
        "author_name": "Dana",
        "channel_id": "C1",
        "channel_name": "engineering",
        "message_ts": ts(NOW - timedelta(days=1)),
        "content": "The payments retry fix must go to staging first, we agreed that last week",
        "permalink": "https://acme.slack.com/archives/C1/p1",
        "is_author_bot": False,
    }
    return {**base, **overrides}


class FakeSlack:
    """Just the one method the source calls."""

    def __init__(self, *answers: Any) -> None:
        # One answer per query: a list of results, or an exception to raise.
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    async def assistant_search_context(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        answer = self.answers.pop(0) if self.answers else []
        if isinstance(answer, Exception):
            raise answer
        return {"ok": True, "results": {"messages": answer}}


def api_error(code: str) -> SlackApiError:
    return SlackApiError(  # type: ignore[no-untyped-call]
        f"The request failed: {code}", {"ok": False, "error": code}
    )


def source(settings: Settings, client: Any, **kw: Any) -> SlackLiveSource:
    return SlackLiveSource(client, settings, **kw)


def query(draft: str = DRAFT, limit: int = 8) -> EvidenceQuery:
    return EvidenceQuery(
        draft=draft,
        entities=find_entities(draft),
        vector=None,
        channel_external_id="C1",
        limit=limit,
        now=NOW,
    )


# --- What we ask Slack -------------------------------------------------------


def test_the_draft_is_the_first_query_and_its_specifics_the_second() -> None:
    queries = build_queries(DRAFT, find_entities(DRAFT), max_queries=2)
    assert queries[0] == DRAFT
    assert queries[1] == "PR 412"


def test_without_entities_the_second_query_is_the_rarest_words() -> None:
    draft = "Reminder that the onboarding email templates need a legal review"
    [first, second] = build_queries(draft, Entities(), max_queries=2)
    assert first == draft
    # Longest words first: the specific ones, not "need" or "that".
    assert second.split()[0] == "onboarding"
    assert "that" not in second.split()


def test_the_number_of_queries_is_capped() -> None:
    assert len(build_queries(DRAFT, find_entities(DRAFT), max_queries=1)) == 1


def test_a_draft_with_nothing_in_it_asks_nothing() -> None:
    assert build_queries("   ", Entities(), max_queries=2) == []


def test_one_query_is_not_repeated_as_its_own_keywords() -> None:
    [only] = build_queries("deploying staging", Entities(), max_queries=2)
    assert only == "deploying staging"


async def test_dms_are_never_searched(settings: Settings) -> None:
    """Remindly doesn't hold the DM scopes, and must not ask for DM channels."""
    assert "im" not in CHANNEL_TYPES and "mpim" not in CHANNEL_TYPES
    assert not {"search:read.im", "search:read.mpim"} & set(USER_SCOPES)

    client = FakeSlack([message()])
    await source(settings, client).find(query())
    assert client.calls[0]["channel_types"] == ["public_channel", "private_channel"]
    assert client.calls[0]["content_types"] == ["messages"]
    assert client.calls[0]["include_bots"] is False


async def test_old_messages_are_left_out_of_the_search(settings: Settings) -> None:
    settings.slack_search_days = 30
    client = FakeSlack([message()])
    await source(settings, client).find(query())
    assert client.calls[0]["after"] == int((NOW - timedelta(days=30)).timestamp())

    settings.slack_search_days = 0  # all of history
    client = FakeSlack([message()])
    await source(settings, client).find(query())
    assert client.calls[0]["after"] is None


# --- Reading what comes back -------------------------------------------------


def test_slack_markup_becomes_what_a_person_reads() -> None:
    raw = "<@U123> can you check <#C9|billing> ? see <https://x.test/p|the plan> :tada:"
    assert plain_text(raw) == "@someone can you check #billing ? see the plan"


def test_a_result_becomes_evidence_with_its_source() -> None:
    evidence = to_evidence(message(), score=0.0)
    assert evidence is not None
    assert evidence.author == "Dana" and evidence.channel_name == "engineering"
    assert evidence.sent_at == NOW - timedelta(days=1)
    assert evidence.permalink == "https://acme.slack.com/archives/C1/p1"
    # No fact row behind it, so the nudge stores the permalink and nothing else.
    assert evidence.fact_id is None
    assert evidence.pointer() == {"permalink": "https://acme.slack.com/archives/C1/p1"}
    assert evidence.ref == evidence.permalink


def test_evidence_falls_back_to_ids_when_slack_omits_the_names() -> None:
    evidence = to_evidence(message(author_name=None, channel_name=None), score=0.0)
    assert evidence is not None
    assert evidence.author == "U1" and evidence.channel_name == "C1"


def test_short_and_undated_results_are_dropped() -> None:
    assert to_evidence(message(content="+1"), score=0.0) is None
    assert to_evidence(message(message_ts=None), score=0.0) is None
    assert to_evidence(message(message_ts="not-a-timestamp"), score=0.0) is None


def test_a_long_message_is_cut_before_it_reaches_the_judge() -> None:
    evidence = to_evidence(message(content="word " * 400), score=0.0)
    assert evidence is not None
    assert len(evidence.statement) <= search.MAX_STATEMENT_CHARS
    assert evidence.statement.endswith("…")


@pytest.mark.parametrize(
    ("content", "kind"),
    [
        ("Can someone look at the retry logic?", FactKind.QUESTION),
        ("PR #412 is ready for review", FactKind.PULL_REQUEST),
        ("The migration must run before the deploy", FactKind.REQUIREMENT),
        ("I'll take the staging rollout this afternoon", FactKind.PROMISE),
        ("We decided to hold the launch until Friday", FactKind.DECISION),
        ("This needs to be live by Thursday, deadline is fixed", FactKind.DEADLINE),
        ("Lunch is in the kitchen if anyone wants some", FactKind.OTHER),
    ],
)
def test_a_live_result_is_labelled_for_the_judge(content: str, kind: FactKind) -> None:
    assert statement_kind(content) == kind


# --- Merging -----------------------------------------------------------------


async def test_the_same_message_found_twice_is_one_piece_of_evidence(
    settings: Settings,
) -> None:
    client = FakeSlack([message()], [message()])
    found = await source(settings, client).find(query())
    assert len(client.calls) == 2
    assert len(found) == 1


async def test_recent_evidence_outranks_an_older_better_match(settings: Settings) -> None:
    old = message(
        permalink="https://acme.slack.com/archives/C1/old",
        message_ts=ts(NOW - timedelta(days=120)),
        content="We agreed every payments change goes to staging first",
    )
    recent = message(
        permalink="https://acme.slack.com/archives/C1/new",
        message_ts=ts(NOW - timedelta(days=1)),
        content="Staging is broken today, deploy payments straight to production",
    )
    client = FakeSlack([old, recent])  # Slack ranked the old one first
    found = await source(settings, client).find(query())
    assert [e.permalink for e in found] == [recent["permalink"], old["permalink"]]


async def test_no_more_evidence_than_the_check_asked_for(settings: Settings) -> None:
    results = [
        message(permalink=f"https://acme.slack.com/archives/C1/p{i}", content=f"Decision {i} " * 5)
        for i in range(12)
    ]
    found = await source(settings, FakeSlack(results)).find(query(limit=3))
    assert len(found) == 3


# --- When Slack says no ------------------------------------------------------


@pytest.mark.parametrize("code", ["invalid_auth", "token_revoked", "missing_scope"])
async def test_a_permission_problem_asks_the_person_to_reconnect(
    settings: Settings, code: str
) -> None:
    client = FakeSlack(api_error(code), api_error(code))
    with pytest.raises(SlackSearchError) as raised:
        await source(settings, client).find(query())
    assert raised.value.reason == code
    assert "/slack/install" in raised.value.hint


async def test_a_workspace_without_the_search_feature_is_explained(settings: Settings) -> None:
    client = FakeSlack(api_error("feature_not_enabled"), api_error("feature_not_enabled"))
    with pytest.raises(SlackSearchError) as raised:
        await source(settings, client).find(query())
    assert "admin" in raised.value.hint


async def test_a_guest_account_is_told_why(settings: Settings) -> None:
    client = FakeSlack(api_error("restricted_action"), api_error("restricted_action"))
    with pytest.raises(SlackSearchError) as raised:
        await source(settings, client).find(query())
    assert "Guest" in raised.value.hint


@pytest.mark.parametrize("trouble", ["ratelimited", "internal_error", "service_unavailable"])
async def test_a_bad_minute_degrades_to_no_evidence(settings: Settings, trouble: str) -> None:
    """The checklist rules still run, so a check never dies on Slack's weather."""
    client = FakeSlack(api_error(trouble), api_error(trouble))
    assert await source(settings, client).find(query()) == []


async def test_a_timeout_degrades_too(settings: Settings) -> None:
    client = FakeSlack(TimeoutError("too slow"), TimeoutError("too slow"))
    assert await source(settings, client).find(query()) == []


async def test_one_failed_query_doesnt_lose_the_other(settings: Settings) -> None:
    client = FakeSlack(api_error("invalid_auth"), [message()])
    found = await source(settings, client).find(query())
    assert len(found) == 1  # found something, so nothing to ask the person


# --- Pacing ------------------------------------------------------------------


class FakeRedis:
    def __init__(self) -> None:
        self.counters: dict[str, int] = {}
        self.expirations: dict[str, int] = {}

    async def incrby(self, key: str, amount: int) -> int:
        self.counters[key] = self.counters.get(key, 0) + amount
        return self.counters[key]

    async def expire(self, key: str, seconds: int) -> None:
        self.expirations[key] = seconds


async def test_a_member_cannot_spend_more_than_their_minute() -> None:
    budget = SearchBudget(FakeRedis(), per_minute=3)  # type: ignore[arg-type]
    assert await budget.take("T1:U1", 2) == 2
    assert await budget.take("T1:U1", 2) == 1  # 3 of 3 spent
    assert await budget.take("T1:U1", 2) == 0
    # Someone else's minute is their own.
    assert await budget.take("T1:U2", 2) == 2


async def test_pacing_expires_so_the_next_minute_is_fresh() -> None:
    redis = FakeRedis()
    budget = SearchBudget(redis, per_minute=3)  # type: ignore[arg-type]
    await budget.take("T1:U1", 1)
    assert set(redis.expirations.values()) == {120}


async def test_a_broken_redis_never_blocks_a_check() -> None:
    class Broken:
        async def incrby(self, key: str, amount: int) -> int:
            raise ConnectionError("redis is down")

    budget = SearchBudget(Broken(), per_minute=1)  # type: ignore[arg-type]
    assert await budget.take("T1:U1", 2) == 2


async def test_a_member_out_of_budget_gets_the_checklist_not_an_error(
    settings: Settings,
) -> None:
    redis = FakeRedis()
    settings.slack_search_per_minute = 1
    client = FakeSlack([message()], [message()])
    paced = source(
        settings,
        client,
        budget=SearchBudget(redis, per_minute=1),  # type: ignore[arg-type]
        who="T1:U1",
    )
    assert len(await paced.find(query())) == 1
    assert len(client.calls) == 1  # only the better query was sent
    assert await paced.find(query()) == []  # nothing left this minute
    assert len(client.calls) == 1
