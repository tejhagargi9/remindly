"""`/remindly` on Slack: the modal, Add, Not useful, Check again and Send.

The views are built by pure functions, so most of this needs nothing running.
The handlers are methods on `RemindlyCommand`, so they can be called directly
with a fake Slack client instead of going through Bolt's dispatch.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from pydantic import SecretStr
from slack_sdk.errors import SlackApiError

from remindly_api.main import create_app
from remindly_api.slack import remindly_command, views
from remindly_api.slack.remindly_command import RemindlyCommand, send_error
from remindly_core.check import CheckResult, EvidenceOut, NudgeOut
from remindly_core.config import Settings
from remindly_core.crypto import generate_key
from remindly_core.models import FeedbackAction, NudgeKind
from remindly_core.slack_installs import SlackUserToken

PROOF = EvidenceOut(
    kind="decision",
    statement="Payments changes go to staging first.",
    author="Dana",
    channel="engineering",
    sent_at=datetime(2026, 12, 5, 9, 30, tzinfo=UTC),
    permalink="https://acme.slack.com/archives/C1/p1",
)
CHECKLIST = EvidenceOut(kind="checklist", statement="Which environment?")
DRAFT = "Deploying the payments retry fix straight to production now"


def nudge(
    kind: NudgeKind = NudgeKind.CONFLICT,
    text: str = "Staging comes first.",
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


def blocks_of(view: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [b for b in view["blocks"] if b.get("type") == kind]


def text_of(view: dict[str, Any]) -> str:
    """Every bit of text in a view, for asking "does this say X?"."""
    return json.dumps(view)


def buttons_of(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every button, wherever it sits: an actions row or a section accessory."""
    found: dict[str, dict[str, Any]] = {}
    candidates = [e for b in view["blocks"] for e in b.get("elements", [])]
    candidates += [b["accessory"] for b in view["blocks"] if isinstance(b.get("accessory"), dict)]
    for element in candidates:
        if element.get("type") == "button":  # a context block's elements are text
            found[str(element["action_id"])] = element
    return found


def sent_back(view: dict[str, Any], typed: str | None = None) -> dict[str, Any]:
    """A view as Slack hands it back: with an id, a hash and the current state."""
    block_id = views.draft_block_id(view)
    if typed is None:
        typed = ""
        for block in view["blocks"]:
            if block.get("block_id") == block_id:
                typed = (block.get("element") or {}).get("initial_value") or ""
    return {
        **view,
        "id": "V1",
        "hash": "1733570000.abcd",
        "state": {"values": {block_id: {views.DRAFT_ACTION: {"value": typed}}}},
    }


# --- The views ---------------------------------------------------------------


def test_the_box_holds_the_message_and_the_nudges_sit_under_it() -> None:
    view = views.result_view(
        DRAFT, result(nudges=[nudge()]), channel_id="C1", channel_name="engineering"
    )
    [box] = blocks_of(view, "input")
    assert box["element"]["initial_value"] == DRAFT
    assert box["element"]["multiline"] is True
    assert view["blocks"].index(box) == 0  # your message first, always
    assert "Conflicts with" in text_of(view) and "Staging comes first." in text_of(view)
    assert "Dana in #engineering, 5 Dec" in text_of(view)
    assert "jump to message" in text_of(view)
    assert views.PRIVACY_NOTE in text_of(view)


def test_send_names_the_channel_it_will_post_to() -> None:
    view = views.result_view(DRAFT, result(), channel_id="C1", channel_name="engineering")
    assert view["submit"]["text"] == "Send to #engineering"
    assert view["callback_id"] == views.SEND_CALLBACK


def test_send_still_works_without_a_channel_name() -> None:
    view = views.result_view(DRAFT, result(), channel_id="C1", channel_name=None)
    assert view["submit"]["text"] == "Send"


def test_a_long_channel_name_is_dropped_rather_than_chopped() -> None:
    """Slack cuts the label at 24 characters; "Send to #engineering-pla" is worse
    than "Send"."""
    view = views.result_view(
        DRAFT, result(), channel_id="C1", channel_name="engineering-platform-team"
    )
    assert view["submit"]["text"] == "Send"
    assert len(view["submit"]["text"]) <= views.MAX_TITLE


def test_a_suggestion_gets_an_add_button_carrying_it() -> None:
    suggestion = "Environment: staging"
    item = nudge(insert=suggestion)
    view = views.result_view(DRAFT, result(nudges=[item]), channel_id="C1", channel_name="eng")
    button = buttons_of(view)[f"{views.ADD_ACTION}:0"]
    assert button["text"]["text"] == "Add"
    assert json.loads(button["value"]) == {"nudge": str(item.id), "insert": suggestion}


def test_a_nudge_with_nothing_to_insert_has_no_button_at_all() -> None:
    view = views.result_view(
        DRAFT, result(nudges=[nudge(insert="")]), channel_id="C1", channel_name="eng"
    )
    assert buttons_of(view).keys() == {views.RECHECK_ACTION}


def test_a_nudge_is_two_blocks_and_the_whole_check_stays_short() -> None:
    """Three nudges used to take eleven blocks and a scroll."""
    nudges = [nudge(insert=f"n{i}") for i in range(3)]
    view = views.result_view(DRAFT, result(nudges=nudges), channel_id="C1", channel_name="eng")
    # box, headline, 3 x (nudge + sources), tools, privacy
    assert len(view["blocks"]) == 10
    assert all(b.get("type") != "actions" for b in view["blocks"][:-2])


def test_add_sits_beside_the_nudge_rather_than_under_it() -> None:
    view = views.result_view(
        DRAFT, result(nudges=[nudge(insert="x")]), channel_id="C1", channel_name="eng"
    )
    [head] = [b for b in view["blocks"] if b.get("accessory")]
    assert head["type"] == "section"
    assert head["accessory"]["action_id"] == f"{views.ADD_ACTION}:0"


@pytest.mark.parametrize(
    ("status", "says"),
    [("complete", "Nothing missing"), ("skipped", "quick one"), ("nudged", "1 thing to check")],
)
def test_the_headline_matches_what_happened(status: str, says: str) -> None:
    nudges = [nudge()] if status == "nudged" else []
    view = views.result_view(DRAFT, result(status, nudges), channel_id="C1", channel_name="eng")
    assert says in text_of(view)
    # You can always send: a clean draft is still a draft you wanted to post.
    assert view["submit"]["text"].startswith("Send")


def test_the_same_person_on_the_same_day_gets_one_line() -> None:
    """Two identical-looking lines differing only in a link you can't see is noise."""
    second = PROOF.model_copy(update={"permalink": "https://acme.slack.com/archives/C1/p2"})
    [line] = views.source_lines([PROOF, second])
    assert line.startswith("Dana in #engineering, 5 Dec")
    assert "|jump to message>" in line and "|another>" in line
    assert line.count("Dana") == 1
    # Both messages stay reachable.
    assert str(PROOF.permalink) in line and str(second.permalink) in line


def test_different_people_keep_their_own_lines() -> None:
    other = PROOF.model_copy(update={"author": "Ravi"})
    lines = views.source_lines([PROOF, other])
    assert len(lines) == 2
    assert lines[0].startswith("Dana") and lines[1].startswith("Ravi")


def test_only_so_many_sources_are_shown() -> None:
    people = [PROOF.model_copy(update={"author": f"P{i}"}) for i in range(5)]
    assert len(views.source_lines(people)) == views.MAX_SOURCES


def test_a_checklist_nudge_says_where_it_came_from() -> None:
    view = views.result_view(
        DRAFT,
        result(nudges=[nudge(NudgeKind.CHECKLIST, "Which environment?", evidence=[CHECKLIST])]),
        channel_id="C1",
        channel_name="eng",
    )
    assert "Remindly checklist" in text_of(view)


def test_an_empty_command_opens_a_box_to_write_in() -> None:
    view = views.draft_view("C1", "engineering")
    assert view["callback_id"] == views.DRAFT_CALLBACK
    assert view["submit"]["text"] == "Check"
    assert blocks_of(view, "input")[0]["element"].get("initial_value") is None


def test_the_loading_view_says_what_is_happening() -> None:
    assert "Checking" in text_of(views.loading_view())


def test_metadata_carries_the_channel_and_nothing_else() -> None:
    view = views.result_view(DRAFT, result(), channel_id="C1", channel_name="eng")
    assert views.read_metadata(view) == ("C1", "eng")
    # The message itself is never in metadata: it lives in the box.
    assert DRAFT not in view["private_metadata"]


def test_unreadable_metadata_is_not_fatal() -> None:
    assert views.read_metadata({"private_metadata": "not json"}) == (None, None)
    assert views.read_metadata({}) == (None, None)


# --- Reading and editing a view ----------------------------------------------


def test_what_the_person_typed_is_what_we_read() -> None:
    original = views.result_view(DRAFT, result(), channel_id="C1", channel_name="e")
    view = sent_back(original, "edited")
    assert views.draft_from_view(view) == "edited"


def test_changing_the_message_keeps_the_nudges() -> None:
    """The view is the only copy of the nudges, so an update must not lose them."""
    original = views.result_view(
        DRAFT,
        result(nudges=[nudge(insert="Environment: staging")]),
        channel_id="C1",
        channel_name="eng",
    )
    updated = views.with_draft(sent_back(original), "a new message")
    assert "Staging comes first." in text_of(updated)
    assert f"{views.ADD_ACTION}:0" in buttons_of(updated)
    [box] = blocks_of(updated, "input")
    assert box["element"]["initial_value"] == "a new message"
    # A new block id is what makes Slack show the new text.
    assert box["block_id"] != views.draft_block_id(original)


def test_a_button_can_be_flipped_without_touching_the_others() -> None:
    view = views.result_view(
        DRAFT,
        result(nudges=[nudge(insert="one"), nudge(text="Second", insert="two")]),
        channel_id="C1",
        channel_name="eng",
    )
    updated = views.mark_button(view, f"{views.ADD_ACTION}:0", "Added", style="primary")
    buttons = buttons_of(updated)
    assert buttons[f"{views.ADD_ACTION}:0"]["text"]["text"] == "Added"
    assert buttons[f"{views.ADD_ACTION}:0"]["style"] == "primary"
    assert buttons[f"{views.ADD_ACTION}:1"]["text"]["text"] == "Add"


def test_a_rebuilt_view_only_has_fields_slack_accepts() -> None:
    view = sent_back(views.result_view(DRAFT, result(), channel_id="C1", channel_name="e"))
    rebuilt = views.rebuild(view, view["blocks"])
    assert set(rebuilt) <= {"type", "callback_id", "title", "blocks", "private_metadata",
                            "submit", "close"}  # fmt: skip


def test_suggestions_go_on_their_own_line_and_never_twice() -> None:
    once = views.append_suggestion(DRAFT, "Environment: staging")
    assert once == f"{DRAFT}\nEnvironment: staging"
    assert views.append_suggestion(once, "Environment: staging") == once
    assert views.append_suggestion(DRAFT, "   ") == DRAFT


def test_blanks_in_a_suggestion_are_found() -> None:
    assert views.placeholders("Environment: <staging/production>") == ["staging/production"]
    assert views.placeholders("<a> and <b> and <a>") == ["a", "b"]
    assert views.placeholders("nothing here") == []


# --- The handlers ------------------------------------------------------------


class FakeSlack:
    def __init__(self) -> None:
        self.opened: list[dict[str, Any]] = []
        self.updated: list[dict[str, Any]] = []
        self.posted: list[dict[str, Any]] = []

    async def views_open(self, *, trigger_id: str, view: dict[str, Any]) -> dict[str, Any]:
        self.opened.append(view)
        return {"ok": True, "view": {"id": "V1", "hash": "h"}}

    async def views_update(self, **kwargs: Any) -> dict[str, Any]:
        self.updated.append(kwargs["view"])
        return {"ok": True}


class FakeAck:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)


class FakeContext(dict):  # type: ignore[type-arg]
    user_id = "U1"
    team_id = "T1"
    enterprise_id = None
    is_enterprise_install = False


TOKEN = SlackUserToken(
    workspace_id=uuid.uuid4(), user_id="U1", token="xoxp-test", scopes=["chat:write"]
)


def handlers(
    monkeypatch: pytest.MonkeyPatch,
    *,
    outcome: CheckResult | str | None = None,
    token: SlackUserToken | None = TOKEN,
    problem: str | None = None,
) -> RemindlyCommand:
    """A command with the database, Slack and the check engine stubbed out."""
    settings = Settings(
        environment="test",
        _env_file=None,
        token_encryption_key=SecretStr(generate_key()),
        public_api_url="https://api.remindly.space",
    )
    command = RemindlyCommand(settings, None, None, None)  # type: ignore[arg-type]
    command.checked = []  # type: ignore[attr-defined]
    command.recorded = []  # type: ignore[attr-defined]
    command.sent = []  # type: ignore[attr-defined]

    async def fake_token(context: Any) -> tuple[SlackUserToken | None, str | None]:
        return token, problem

    async def fake_check(context: Any, tok: Any, **kwargs: Any) -> CheckResult | str:
        command.checked.append(kwargs["draft"])  # type: ignore[attr-defined]
        return outcome if outcome is not None else result()

    async def fake_feedback(value: str, action: FeedbackAction) -> None:
        command.recorded.append((value, action))  # type: ignore[attr-defined]

    async def fake_post(tok: str, channel: str, text: str) -> None:
        command.sent.append((tok, channel, text))  # type: ignore[attr-defined]

    monkeypatch.setattr(command, "user_token", fake_token)
    monkeypatch.setattr(command, "check", fake_check)
    monkeypatch.setattr(command, "feedback", fake_feedback)
    monkeypatch.setattr(command, "post_as_user", fake_post)
    return command


def bare_command() -> RemindlyCommand:
    """A command with nothing wired up: for the handlers that touch nothing."""
    settings = Settings(environment="test", _env_file=None)
    return RemindlyCommand(settings, None, None, None)  # type: ignore[arg-type]


def command_payload(text: str = DRAFT) -> dict[str, Any]:
    return {
        "text": text,
        "channel_id": "C1",
        "channel_name": "engineering",
        "trigger_id": "123.456.abc",
    }


async def test_a_command_with_a_message_shows_loading_then_the_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = handlers(monkeypatch, outcome=result(nudges=[nudge()]))
    client = FakeSlack()
    await command.on_command(command_payload(), client, FakeContext(), FakeAck())  # type: ignore[arg-type]

    # Opened before the check, because a trigger_id doesn't wait.
    assert "Checking" in text_of(client.opened[0])
    assert command.checked == [DRAFT]  # type: ignore[attr-defined]
    [shown] = client.updated
    assert shown["callback_id"] == views.SEND_CALLBACK
    assert views.draft_from_view(sent_back(shown)) == DRAFT


async def test_a_bare_command_opens_the_box_and_checks_nothing_yet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = handlers(monkeypatch)
    client = FakeSlack()
    await command.on_command(command_payload(""), client, FakeContext(), FakeAck())  # type: ignore[arg-type]

    assert client.opened[0]["callback_id"] == views.DRAFT_CALLBACK
    assert client.updated == [] and command.checked == []  # type: ignore[attr-defined]


async def test_someone_who_has_not_connected_is_told_how(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = handlers(monkeypatch, token=None, problem="Connect: <https://x/slack/install|here>")
    client = FakeSlack()
    await command.on_command(command_payload(), client, FakeContext(), FakeAck())  # type: ignore[arg-type]

    assert "/slack/install" in text_of(client.updated[0])
    assert command.checked == []  # type: ignore[attr-defined]


async def test_a_search_the_person_must_fix_replaces_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never a clean-looking result when nothing was actually searched."""
    command = handlers(monkeypatch, outcome="Reconnect Remindly to keep checking.")
    client = FakeSlack()
    await command.on_command(command_payload(), client, FakeContext(), FakeAck())  # type: ignore[arg-type]

    [shown] = client.updated
    assert "Reconnect Remindly" in text_of(shown)
    assert shown["callback_id"] != views.SEND_CALLBACK  # nothing to send


async def test_add_puts_the_suggestion_in_the_box_and_keeps_your_edits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = handlers(monkeypatch)
    client = FakeSlack()
    item = nudge(insert="Environment: staging")
    view = sent_back(
        views.result_view(DRAFT, result(nudges=[item]), channel_id="C1", channel_name="eng"),
        "I edited this myself",
    )
    action = {
        "action_id": f"{views.ADD_ACTION}:0",
        "value": json.dumps({"nudge": str(item.id), "insert": "Environment: staging"}),
    }
    await command.on_add(action, {"view": view}, client)  # type: ignore[arg-type]

    [updated] = client.updated
    assert views.draft_from_view(sent_back(updated)) == (
        "I edited this myself\nEnvironment: staging"
    )
    assert buttons_of(updated)[f"{views.ADD_ACTION}:0"]["text"]["text"] == "Added"
    assert command.recorded == [(action["value"], FeedbackAction.ADDED)]  # type: ignore[attr-defined]


async def test_adding_the_same_thing_twice_does_not_duplicate_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = handlers(monkeypatch)
    client = FakeSlack()
    item = nudge(insert="Environment: staging")
    view = views.result_view(DRAFT, result(nudges=[item]), channel_id="C1", channel_name="eng")
    action = {
        "action_id": f"{views.ADD_ACTION}:0",
        "value": json.dumps({"nudge": str(item.id), "insert": "Environment: staging"}),
    }
    await command.on_add(action, {"view": sent_back(view)}, client)  # type: ignore[arg-type]
    await command.on_add(action, {"view": sent_back(client.updated[0])}, client)  # type: ignore[arg-type]

    text = views.draft_from_view(sent_back(client.updated[-1]))
    assert text.count("Environment: staging") == 1


async def test_check_again_runs_on_what_is_in_the_box_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = handlers(monkeypatch, outcome=result("complete"))
    client = FakeSlack()
    view = sent_back(
        views.result_view(DRAFT, result(nudges=[nudge()]), channel_id="C1", channel_name="eng"),
        "Deploying to staging first, then production",
    )
    action = {"action_id": views.RECHECK_ACTION, "value": "recheck"}
    await command.on_recheck(action, {"view": view}, client, FakeContext())  # type: ignore[arg-type]

    assert command.checked == ["Deploying to staging first, then production"]  # type: ignore[attr-defined]
    # Says something immediately, then shows the new answer.
    assert "Checking" in text_of(client.updated[0])
    assert "Nothing missing" in text_of(client.updated[-1])
    assert views.draft_from_view(sent_back(client.updated[-1])) == (
        "Deploying to staging first, then production"
    )


# --- Send --------------------------------------------------------------------


async def test_send_posts_as_the_person_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    command = handlers(monkeypatch)
    ack = FakeAck()
    view = sent_back(
        views.result_view(DRAFT, result(), channel_id="C1", channel_name="eng"),
        "Deploying to staging first",
    )
    await command.on_send(ack, {"view": view}, FakeContext())  # type: ignore[arg-type]

    assert command.sent == [("xoxp-test", "C1", "Deploying to staging first")]  # type: ignore[attr-defined]
    assert ack.calls == [{}]  # an empty ack closes the modal


async def test_send_refuses_while_a_blank_is_unfilled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Slack would turn `<staging/production>` into a broken link if it went out."""
    command = handlers(monkeypatch)
    ack = FakeAck()
    view = sent_back(
        views.result_view(DRAFT, result(), channel_id="C1", channel_name="eng"),
        f"{DRAFT}\nEnvironment: <staging/production>",
    )
    await command.on_send(ack, {"view": view}, FakeContext())  # type: ignore[arg-type]

    assert command.sent == []  # type: ignore[attr-defined]
    [call] = ack.calls
    assert call["response_action"] == "errors"
    assert "staging/production" in next(iter(call["errors"].values()))


async def test_send_without_a_channel_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    command = handlers(monkeypatch)
    ack = FakeAck()
    view = sent_back(views.result_view(DRAFT, result(), channel_id=None, channel_name=None))
    await command.on_send(ack, {"view": view}, FakeContext())  # type: ignore[arg-type]

    assert command.sent == []  # type: ignore[attr-defined]
    assert ack.calls[0]["response_action"] == "errors"


async def test_send_when_slack_refuses_explains_why(monkeypatch: pytest.MonkeyPatch) -> None:
    command = handlers(monkeypatch)

    async def refuse(token: str, channel: str, text: str) -> None:
        raise SlackApiError(  # type: ignore[no-untyped-call]
            "failed", {"ok": False, "error": "not_in_channel"}
        )

    monkeypatch.setattr(command, "post_as_user", refuse)
    ack = FakeAck()
    view = sent_back(views.result_view(DRAFT, result(), channel_id="C1", channel_name="eng"))
    await command.on_send(ack, {"view": view}, FakeContext())  # type: ignore[arg-type]

    assert "not in that channel" in next(iter(ack.calls[0]["errors"].values()))


async def test_send_by_someone_whose_token_went_away(monkeypatch: pytest.MonkeyPatch) -> None:
    command = handlers(monkeypatch, token=None, problem="Reconnect Remindly.")
    ack = FakeAck()
    view = sent_back(views.result_view(DRAFT, result(), channel_id="C1", channel_name="eng"))
    await command.on_send(ack, {"view": view}, FakeContext())  # type: ignore[arg-type]

    assert command.sent == []  # type: ignore[attr-defined]
    assert ack.calls[0]["response_action"] == "update"


@pytest.mark.parametrize(
    ("code", "says"),
    [
        ("not_in_channel", "not in that channel"),
        ("msg_too_long", "too long"),
        ("restricted_action", "wouldn't let"),
        ("something_new", "Copy your message"),
    ],
)
def test_every_send_failure_tells_the_person_what_to_do(code: str, says: str) -> None:
    assert says in send_error(code)


# --- Feedback ----------------------------------------------------------------


async def test_feedback_reads_the_nudge_id_off_the_button(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[Any] = []

    async def fake_record(sessionmaker: Any, nudge_id: uuid.UUID, action: Any) -> bool:
        recorded.append((nudge_id, action))
        return True

    monkeypatch.setattr(remindly_command, "record_feedback", fake_record)
    command = bare_command()
    nudge_id = uuid.uuid4()
    await command.feedback(json.dumps({"nudge": str(nudge_id)}), FeedbackAction.ADDED)
    assert recorded == [(nudge_id, FeedbackAction.ADDED)]


@pytest.mark.parametrize("value", ["", "not json", '{"nudge": "not-a-uuid"}', "{}"])
async def test_a_button_without_a_usable_id_records_nothing(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    called = False

    async def fake_record(*args: Any, **kwargs: Any) -> bool:
        nonlocal called
        called = True
        return True

    monkeypatch.setattr(remindly_command, "record_feedback", fake_record)
    command = bare_command()
    await command.feedback(value, FeedbackAction.ADDED)
    assert not called


async def test_a_failure_to_record_never_breaks_a_click(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def explode(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("database is down")

    monkeypatch.setattr(remindly_command, "record_feedback", explode)
    command = bare_command()
    await command.feedback(json.dumps({"nudge": str(uuid.uuid4())}), FeedbackAction.ADDED)


# --- The same check over HTTP (/internal/check) ------------------------------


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


SLACK_CHECK: dict[str, object] = {
    "platform": "slack",
    "workspace_external_id": "T1",
    "channel_external_id": "C1",
    "user_external_id": "U1",
    "draft": DRAFT,
}


async def _post(settings: Settings, body: dict[str, object]) -> httpx.Response:
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post("/internal/check", json=body)


@pytest.mark.integration
async def test_a_member_who_has_not_connected_is_asked_to(migrated_db: str) -> None:
    """409, with the install link: a check can't run as someone with no token."""
    response = await _post(_slack_settings(migrated_db), SLACK_CHECK)
    assert response.status_code == 409
    assert "/slack/install" in response.json()["detail"]


@pytest.mark.integration
async def test_a_slack_check_without_slack_configured_is_unavailable(migrated_db: str) -> None:
    settings = Settings(environment="test", _env_file=None, database_url=migrated_db)
    assert (await _post(settings, SLACK_CHECK)).status_code == 503


# --- Slack's limits ----------------------------------------------------------


def crowded_view() -> dict[str, Any]:
    """The biggest view Remindly can produce: a long draft and full nudges."""
    nudges = [
        nudge(
            text="x" * 400,
            insert="y" * 300,
            evidence=[PROOF, PROOF, PROOF],
        )
        for _ in range(5)
    ]
    return views.result_view(
        "d" * 5000,
        result(nudges=nudges),
        channel_id="C1",
        channel_name="a-very-long-channel-name-indeed",
    )


def test_the_biggest_view_still_fits_what_slack_accepts() -> None:
    """Over any of these Slack rejects the view outright: the modal never opens."""
    view = crowded_view()
    assert len(view["blocks"]) <= views.MAX_BLOCKS
    assert len(view["private_metadata"]) <= views.MAX_METADATA
    for key in ("title", "submit", "close"):
        assert len(view[key]["text"]) <= views.MAX_TITLE, key
    assert len(view["callback_id"]) <= 255

    for block in view["blocks"]:
        if block.get("type") == "section":
            assert len(block["text"]["text"]) <= views.MAX_SECTION
        for element in block.get("elements", []):
            if element.get("type") == "button":
                assert len(element["value"]) <= views.MAX_BUTTON_VALUE
                assert len(element["text"]["text"]) <= 75
            assert len(str(element.get("action_id", ""))) <= 255


def test_the_message_box_never_asks_for_more_than_slack_allows() -> None:
    """`max_length` must be 1..3000; 4000 would have the view refused."""
    element = blocks_of(crowded_view(), "input")[0]["element"]
    assert 1 <= element["max_length"] <= 3000
    assert len(element["initial_value"]) <= element["max_length"]


# --- What happens to a nudge nobody pressed -----------------------------------


def test_the_view_remembers_which_nudges_are_still_unanswered() -> None:
    nudges = [nudge(insert="one"), nudge(text="Second")]
    view = views.result_view(DRAFT, result(nudges=nudges), channel_id="C1", channel_name="eng")
    assert views.shown_nudges(view) == [str(n.id) for n in nudges]
    assert views.added_nudges(view) == []
    # Ids only: nothing the team wrote goes into metadata.
    assert "Second" not in view["private_metadata"]


def test_adding_one_moves_it_out_of_unanswered() -> None:
    nudges = [nudge(insert="one"), nudge(text="Second")]
    view = views.result_view(DRAFT, result(nudges=nudges), channel_id="C1", channel_name="eng")
    moved = views.mark_added(view, str(nudges[0].id))
    assert views.shown_nudges(moved) == [str(nudges[1].id)]
    assert views.added_nudges(moved) == [str(nudges[0].id)]
    assert views.read_metadata(moved) == ("C1", "eng")  # the channel survives


def test_an_unknown_id_changes_nothing() -> None:
    view = views.result_view(DRAFT, result(nudges=[nudge()]), channel_id="C1", channel_name="eng")
    assert views.shown_nudges(views.mark_added(view, "not-a-nudge")) == views.shown_nudges(view)


async def test_sending_records_the_nudges_you_passed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No dismiss button: sending without adding is the signal."""
    command = handlers(monkeypatch)
    recorded: list[tuple[str, FeedbackAction]] = []

    async def fake_record(nudge_id: str, action: FeedbackAction) -> None:
        recorded.append((nudge_id, action))

    monkeypatch.setattr(command, "record", fake_record)
    kept, ignored = nudge(insert="Environment: staging"), nudge(text="Second")
    view = views.result_view(
        DRAFT, result(nudges=[kept, ignored]), channel_id="C1", channel_name="eng"
    )
    body = {"view": sent_back(views.mark_added(view, str(kept.id)))}
    await command.on_send(FakeAck(), body, FakeContext())  # type: ignore[arg-type]

    assert recorded == [(str(ignored.id), FeedbackAction.DISMISSED)]


async def test_a_message_that_never_goes_out_records_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed send is not a judgement on the nudges."""
    command = handlers(monkeypatch)
    recorded: list[Any] = []
    monkeypatch.setattr(command, "record", lambda *a: recorded.append(a))

    async def refuse(token: str, channel: str, text: str) -> None:
        raise SlackApiError("failed", {"ok": False, "error": "not_in_channel"})  # type: ignore[no-untyped-call]

    monkeypatch.setattr(command, "post_as_user", refuse)
    view = views.result_view(DRAFT, result(nudges=[nudge()]), channel_id="C1", channel_name="eng")
    await command.on_send(FakeAck(), {"view": sent_back(view)}, FakeContext())  # type: ignore[arg-type]
    assert recorded == []


async def test_add_tells_the_view_it_was_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    command = handlers(monkeypatch)
    client = FakeSlack()
    item = nudge(insert="Environment: staging")
    view = views.result_view(DRAFT, result(nudges=[item]), channel_id="C1", channel_name="eng")
    action = {
        "action_id": f"{views.ADD_ACTION}:0",
        "value": json.dumps({"nudge": str(item.id), "insert": "Environment: staging"}),
    }
    await command.on_add(action, {"view": sent_back(view)}, client)  # type: ignore[arg-type]

    [updated] = client.updated
    assert views.shown_nudges(updated) == []
    assert views.added_nudges(updated) == [str(item.id)]


# --- The wait ----------------------------------------------------------------


def test_waiting_shows_you_your_own_message() -> None:
    view = views.loading_view(DRAFT)
    assert f"> {DRAFT}" in text_of(view)
    assert "Checking it against" in text_of(view)
    # Not an input: an update would replace it, losing anything typed meanwhile.
    assert blocks_of(view, "input") == []


def test_a_long_message_is_cut_before_it_fills_the_wait() -> None:
    assert len(views.quote("x" * 5000)) <= 700


def test_each_line_of_your_message_is_quoted() -> None:
    assert views.quote("one\ntwo") == "> one\n> two"
