"""Check engine steps that need no database or model: skip, classify, entities,
rules, parsing the judge's answer, ranking."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest

from remindly_core import llm
from remindly_core.check import classify, judge, rules
from remindly_core.check.evidence import Evidence
from remindly_core.check.retrieve import keyword_query, permalink
from remindly_core.models import FactKind, NudgeKind, Platform

# --- Skip ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "draft",
    ["ok", "Thanks!", "thank you all", "lol", "👍👍", "on my way", "good morning team", "  "],
)
def test_casual_drafts_are_skipped(draft: str) -> None:
    assert classify.skip_reason(draft, classify.find_entities(draft)) is not None


def test_short_drafts_are_skipped_unless_they_name_something() -> None:
    assert classify.skip_reason("will do it soon", classify.Entities()) == "too_short"
    draft = "PR #412 is up"
    assert classify.skip_reason(draft, classify.find_entities(draft)) is None


def test_normal_drafts_are_checked() -> None:
    draft = "Deploying the payments retry fix this afternoon"
    assert classify.skip_reason(draft, classify.find_entities(draft)) is None


# --- Classify and entities ----------------------------------------------------


@pytest.mark.parametrize(
    ("draft", "expected"),
    [
        ("PR #412 is ready for review", "pr_update"),
        ("Deploying the payments service to staging now", "deploy_notice"),
        ("Checkout is broken after the last change", "bug_report"),
        ("I'm OOO tomorrow, Dana is covering for me", "handoff"),
        ("The client wants the invoice by Monday", "client_update"),
        ("Does anyone know who owns the alerting dashboard?", "question"),
        ("Working on the onboarding email templates today", "general"),
    ],
)
def test_message_types(draft: str, expected: str) -> None:
    assert classify.message_type(draft) == expected


def test_entities() -> None:
    e = classify.find_entities(
        "PR #412 and pull request 77, see https://github.com/acme/api/pull/413 for PAY-123"
    )
    assert e.prs == ["77", "412", "413"]
    assert e.issues == ["PAY-123"]
    assert e.urls == ["https://github.com/acme/api/pull/413"]
    assert classify.find_entities("posted in #general").prs == []


def test_keyword_query_drops_stopwords_and_short_words() -> None:
    assert keyword_query("Is the launch on Thursday?") == "launch | thursday"
    assert keyword_query("ok ok") is None


def test_discord_permalink_points_into_threads() -> None:
    assert permalink(Platform.DISCORD, "g", "c", None, "m") == "https://discord.com/channels/g/c/m"
    assert permalink(Platform.DISCORD, "g", "c", "t", "m") == "https://discord.com/channels/g/t/m"


# --- Rules --------------------------------------------------------------------


def gaps(draft: str, *, has_attachments: bool = False) -> list[str]:
    found = rules.find_gaps(
        draft,
        classify.message_type(draft),
        classify.find_entities(draft),
        has_attachments=has_attachments,
    )
    return [g.field for g in found]


def test_pr_update_without_a_pr() -> None:
    assert gaps("The retry PR is ready for review") == ["pr_link"]
    assert gaps("PR #412 is ready for review") == []
    assert gaps("Review done: https://github.com/acme/api/pull/9") == []


def test_mentioned_attachment_that_isnt_there() -> None:
    assert gaps("Error log attached, the import keeps failing") == ["attachment"]
    assert gaps("Error log attached, the import keeps failing", has_attachments=True) == []


def test_deploy_without_an_environment() -> None:
    assert gaps("Deployed the payments retry fix, shout if anything breaks") == ["environment"]
    assert gaps("Deployed the payments retry fix to staging") == []
    # A launch announcement isn't a deploy action.
    assert gaps("Launch moved to Friday, please plan around it") == []


# --- Judge output -------------------------------------------------------------


def evidence(statement: str = "Launch moved to Friday.") -> Evidence:
    return Evidence(
        fact_id=uuid.uuid4(),
        kind=FactKind.DECISION,
        statement=statement,
        author="Dana",
        channel_name="general",
        sent_at=datetime(2026, 12, 4, tzinfo=UTC),
        permalink="https://discord.com/channels/g/c/m",
        score=1.0,
    )


def nudge(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "kind": "conflict",
        "text": "Launch moved to Friday (E1).",
        "insert_text": "",
        "evidence": ["E1"],
        "confidence": 0.9,
    }
    return {**base, **overrides}


def test_parse_keeps_cited_nudges_and_cleans_ids() -> None:
    ev = [evidence()]
    gap = rules.ChecklistGap("pr_link", "Which PR?", "PR: <link>")
    raw = json.dumps(
        {
            "nudges": [
                nudge(),
                nudge(kind="checklist", text="Add the PR (C1).", evidence=["c1"]),
                nudge(evidence=[]),  # uncited: may be invented
                nudge(evidence=["E9"]),  # cites evidence that wasn't given
                nudge(kind="tone"),  # not a kind we show
            ]
        }
    )
    out = judge.parse(raw, ev, [gap])
    assert [(c.kind, c.text) for c in out] == [
        (NudgeKind.CONFLICT, "Launch moved to Friday."),
        (NudgeKind.CHECKLIST, "Add the PR."),
    ]
    assert out[0].evidence == ev and out[1].gaps == [gap]


def test_parse_rejects_non_json() -> None:
    with pytest.raises(llm.LLMError):
        judge.parse("nope", [], [])


def candidate(text: str, confidence: float, kind: NudgeKind = NudgeKind.MISSING_CONTEXT,
              ev: Evidence | None = None) -> judge.Candidate:  # fmt: skip
    return judge.Candidate(kind, text, "", confidence, evidence=[ev or evidence()])


def test_rank_filters_dedupes_and_caps() -> None:
    shared = evidence()
    out = judge.rank(
        [
            candidate("Low confidence", 0.3),
            candidate("Launch moved to Friday", 0.9, ev=shared),
            candidate("launch moved to friday!", 0.8),  # same text
            candidate("Same evidence, other words", 0.85, ev=shared),  # same evidence
            candidate("Muted kind", 0.95, kind=NudgeKind.PROMISE),
            candidate("Second", 0.7),
            candidate("Third", 0.65),
            candidate("Fourth", 0.62),
        ],
        threshold=0.6,
        max_nudges=3,
        quiet_kinds={NudgeKind.PROMISE},
    )
    assert [c.text for c in out] == ["Launch moved to Friday", "Second", "Third"]


def test_rules_only_fallback() -> None:
    gap = rules.ChecklistGap("environment", "Which environment?", "Environment: <env>")
    [c] = judge.rules_only([gap])
    assert c.kind == NudgeKind.CHECKLIST and c.insert_text == "Environment: <env>"
    assert c.confidence == judge.RULE_ONLY_CONFIDENCE
