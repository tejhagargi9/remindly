"""/remindly reply: final text, sources, the private embed and its buttons."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import discord

from remindly_core.check import CheckResult, EvidenceOut, NudgeOut
from remindly_core.models import NudgeKind
from remindly_discord.remindly_command import (
    MAX_DRAFT,
    DraftState,
    NudgeView,
    _code_block,
    _post_target,
    final_text,
    render,
    source_line,
)

PROOF = EvidenceOut(
    kind="decision",
    statement="The launch has been moved to Friday 2026-12-11.",
    author="Dana",
    channel="general",
    sent_at=datetime(2026, 12, 4, 16, 26, tzinfo=UTC),
    permalink="https://discord.com/channels/1/2/3",
)


def nudge(kind: NudgeKind, text: str, insert: str = "") -> NudgeOut:
    evidence = [PROOF] if kind != NudgeKind.CHECKLIST else [
        EvidenceOut(kind="checklist", statement=text)
    ]  # fmt: skip
    return NudgeOut(
        id=uuid.uuid4(), kind=kind, text=text, insert_text=insert, confidence=0.9,
        evidence=evidence,
    )  # fmt: skip


def result(status: str = "nudged", nudges: list[NudgeOut] | None = None) -> CheckResult:
    return CheckResult(
        check_id=uuid.uuid4(),
        status=status,
        message_type="deploy_notice",
        nudges=nudges or [],
        latency_ms=1200,
    )


NUDGES = [
    nudge(NudgeKind.CONFLICT, "Dana moved the launch to Friday, Dec 11."),
    nudge(NudgeKind.CHECKLIST, "Which environment?", "Environment: <staging/production>"),
    nudge(
        NudgeKind.MISSING_CONTEXT,
        "Payments needs migration 0091 first.",
        "Needs migration 0091 first.",
    ),
]


def test_final_text_appends_added_suggestions_in_order() -> None:
    draft = "Deploying the payments fix  "
    assert final_text(draft, NUDGES, set()) == "Deploying the payments fix"
    assert final_text(draft, NUDGES, {2, 1}) == (
        "Deploying the payments fix\nEnvironment: <staging/production>\nNeeds migration 0091 first."
    )
    assert final_text(draft, NUDGES, {0}) == "Deploying the payments fix"  # nothing to insert


def test_source_line() -> None:
    assert source_line(PROOF) == (
        "Dana in #general, 4 Dec · [jump to message](https://discord.com/channels/1/2/3)"
    )
    assert source_line(EvidenceOut(kind="checklist", statement="x")) == "Remindly checklist"


def test_render_nudged() -> None:
    state = DraftState("Launch is Thursday", result(nudges=NUDGES), added={1}, not_useful={2})
    embed = render(state)
    assert embed.title == "Remindly found 3 things to check"
    assert embed.description == "> Launch is Thursday\n> Environment: <staging/production>"
    names = [f.name for f in embed.fields]
    assert names == [
        "1. Conflicts with",
        "2. Usually included · added",
        "3. Missing context · marked not useful",
    ]
    assert "Source: Dana in #general" in (embed.fields[0].value or "")
    assert embed.footer.text and "Only you can see this" in embed.footer.text


def test_render_complete_skipped_posted_and_too_long() -> None:
    assert render(DraftState("Working on the emails", result("complete"))).title == "Looks complete"
    assert (render(DraftState("thanks!", result("skipped"))).title or "").startswith("Looks like")
    posted = DraftState("hi", result("complete"), posted=True)
    assert render(posted).title == "Posted ✓"
    long = render(DraftState("x" * (MAX_DRAFT + 5), result("complete")))
    assert long.footer.text and "Too long to post" in long.footer.text


def test_code_block_cant_be_broken_out_of() -> None:
    block = _code_block("see ```inner``` here")
    assert block.startswith("```\n") and block.endswith("\n```")
    assert block.count("```") == 2


def labels(view: NudgeView) -> list[str]:
    return [item.label or "" for item in view.children if isinstance(item, discord.ui.Button)]


async def test_buttons_follow_the_nudges() -> None:
    bot: Any = MagicMock()
    state = DraftState("Deploying", result(nudges=NUDGES), added={1})
    view = NudgeView(bot, state, attachment=None, can_post=True)
    assert labels(view) == [
        "Added 2", "Add 3",
        "Not useful 1", "Not useful 2", "Not useful 3",
        "Post", "Add all", "Edit",
    ]  # fmt: skip

    no_post = NudgeView(
        bot, DraftState("ok then", result("complete")), attachment=None, can_post=False
    )
    assert labels(no_post) == ["Edit", "Copy"]  # no Post: Copy is the way out
    assert "Manage Webhooks" in (
        render(DraftState("ok then", result("complete")), can_post=False).footer.text or ""
    )

    too_long = NudgeView(
        bot, DraftState("x" * (MAX_DRAFT + 1), result("complete")), attachment=None, can_post=True
    )
    post = [b for b in too_long.children if isinstance(b, discord.ui.Button) and b.label == "Post"]
    assert post and post[0].disabled

    state.posted = True
    view.build()
    assert view.children == []


def test_post_target_uses_the_parent_for_threads() -> None:
    text = MagicMock(spec=discord.TextChannel)
    thread = MagicMock(spec=discord.Thread)
    thread.parent = text
    assert _post_target(text) == (text, None)
    assert _post_target(thread) == (text, thread)
    assert _post_target(MagicMock(spec=discord.VoiceChannel)) == (None, None)


def test_placeholders_are_found_and_filled() -> None:
    from remindly_discord.remindly_command import fill, placeholders

    text = "Environment: <staging/production>, PR <link> and <link>"
    assert placeholders(text) == ["staging/production", "link"]
    assert fill(text, {"staging/production": "production", "link": "#412"}) == (
        "Environment: production, PR #412 and #412"
    )
    assert placeholders("Needs migration 0091 first.") == []


def test_filled_suggestions_go_into_the_message() -> None:
    state = DraftState("Deploying", result(nudges=NUDGES))
    assert state.needs_filling(1) == ["staging/production"]
    assert state.needs_filling(2) == []
    state.filled[1] = "Environment: production"
    state.added |= {1, 2}
    assert state.needs_filling(1) == []
    assert state.final_text() == ("Deploying\nEnvironment: production\nNeeds migration 0091 first.")


async def test_fill_popup_asks_only_for_the_blanks() -> None:
    from remindly_discord.remindly_command import FillModal

    bot: Any = MagicMock()
    view = NudgeView(bot, DraftState("Deploying", result(nudges=NUDGES)), attachment=None,
                     can_post=True)  # fmt: skip
    modal = FillModal(view, [1, 2])
    assert list(modal.fields) == ["staging/production"]
