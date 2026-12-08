"""The Block Kit surfaces for `/remindly`, and the pure functions behind them.

Everything here builds or reads a view; nothing calls Slack. That keeps the
interesting decisions unit-testable, the way the Discord side keeps `render`
and `final_text` pure.

**Where the state lives.** Slack hands a modal back on every interaction, so the
view *is* the state: your message sits in an input block and comes back in
`view.state.values`, and each nudge's suggestion rides in its button's `value`.
Nothing is kept on the server between clicks. That isn't only convenient — a
Slack check's nudges are never stored (see `remindly_core.check.evidence`), so
there would be nothing to read back even if we wanted to, and a Redis copy would
quietly break the promise the privacy page makes.

`private_metadata` therefore carries only where the message is going: a channel
id and name, which are not content.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from remindly_core.check import CheckResult, EvidenceOut, NudgeOut
from remindly_core.check.engine import MAX_DRAFT_CHARS
from remindly_core.models import NudgeKind

Block = dict[str, Any]
View = dict[str, Any]

# Callback ids (which modal came back) and action ids (which button was pressed).
DRAFT_CALLBACK = "remindly_draft"
SEND_CALLBACK = "remindly_send"
DRAFT_BLOCK = "remindly_draft_block"
DRAFT_ACTION = "remindly_draft_text"
ADD_ACTION = "remindly_add"
RECHECK_ACTION = "remindly_recheck"

TITLE = "Remindly"
# Slack's own limits. Going over any of them is not a cut-off string but a
# rejected view: the modal simply never opens.
MAX_TITLE = 24  # title, submit and close
MAX_SECTION = 3000
MAX_METADATA = 3000
MAX_BUTTON_VALUE = 2000
MAX_BLOCKS = 100
# A plain_text_input takes `max_length` of at most 3000, which is less than a
# draft may be (MAX_DRAFT_CHARS). The check still sees the whole thing; it is
# the box that can't hold more.
MAX_BOX_CHARS = min(3000, MAX_DRAFT_CHARS)

KIND_LABELS = {
    NudgeKind.CONFLICT: "Conflicts with",
    NudgeKind.MISSING_CONTEXT: "Missing context",
    NudgeKind.OPEN_QUESTION: "Open question",
    NudgeKind.PROMISE: "Promise",
    NudgeKind.CHECKLIST: "Usually included",
}
# Sources shown per nudge: enough to prove the point, not a wall of links.
TOOLS_BLOCK = "remindly_tools"
MAX_SOURCES = 2
MAX_LINKS_PER_SOURCE = 3

PRIVACY_NOTE = (
    "Only you can see this. Nothing is posted until you press Send, and nothing "
    "from Slack is stored."
)

# A blank in a suggestion, e.g. "Environment: <staging/production>".
_PLACEHOLDER = re.compile(r"<([^<>\n]{1,45})>")


def quote(text: str, limit: int = 600) -> str:
    """The person's own words, as a Slack blockquote."""
    clipped = text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
    lines = clipped.splitlines() or [""]
    return "\n".join(f"> {line}" for line in lines)


def placeholders(text: str) -> list[str]:
    """The blanks in a suggestion, in order, without repeats."""
    return list(dict.fromkeys(_PLACEHOLDER.findall(text)))


def append_suggestion(draft: str, suggestion: str) -> str:
    """A suggestion goes on its own line at the end, and never twice."""
    suggestion = suggestion.strip()
    if not suggestion or suggestion in draft:
        return draft
    return f"{draft.rstrip()}\n{suggestion}"


# --- Small builders ----------------------------------------------------------


def _text(text: str, kind: str = "mrkdwn") -> dict[str, str]:
    return {"type": kind, "text": text[:MAX_SECTION]}


def _plain(text: str, limit: int = 150) -> dict[str, Any]:
    return {"type": "plain_text", "text": text[:limit], "emoji": True}


def section(text: str) -> Block:
    return {"type": "section", "text": _text(text)}


def context(text: str) -> Block:
    return {"type": "context", "elements": [_text(text)]}


def draft_block(text: str, revision: int = 0) -> Block:
    """The message itself, editable in place.

    The block id carries a revision because Slack keeps whatever the person has
    typed when a view is updated: a new id is what makes a changed
    `initial_value` actually show up.
    """
    element: dict[str, Any] = {
        "type": "plain_text_input",
        "action_id": DRAFT_ACTION,
        "multiline": True,
        "max_length": MAX_BOX_CHARS,
        "placeholder": _plain("What you're about to post"),
    }
    if text:  # Slack rejects an empty initial_value
        element["initial_value"] = text[:MAX_BOX_CHARS]
    return {
        "type": "input",
        "block_id": f"{DRAFT_BLOCK}:{revision}",
        "label": _plain("Your message"),
        "element": element,
    }


def _who(evidence: EvidenceOut) -> str:
    """Who said it and when, without the link."""
    if evidence.kind == "checklist":
        return "Remindly checklist"
    who = " in ".join(
        p for p in (evidence.author, f"#{evidence.channel}" if evidence.channel else None) if p
    )
    when = f", {evidence.sent_at.day} {evidence.sent_at:%b}" if evidence.sent_at else ""
    return f"{who}{when}" if who else "Team memory"


def source_line(evidence: EvidenceOut) -> str:
    line = _who(evidence)
    if evidence.permalink:
        line += f" · <{evidence.permalink}|jump to message>"
    return line


def source_lines(evidence: list[EvidenceOut]) -> list[str]:
    """One line per person-and-day, however many messages they sent then.

    Someone who said the same thing twice in a morning would otherwise get two
    identical-looking lines differing only in a link you cannot see. Every
    message stays reachable; they just share a line.
    """
    grouped: dict[str, list[EvidenceOut]] = {}
    for item in evidence:
        grouped.setdefault(_who(item), []).append(item)

    lines = []
    for who, items in list(grouped.items())[:MAX_SOURCES]:
        links = [
            f"<{item.permalink}|{'jump to message' if i == 0 else 'another'}>"
            for i, item in enumerate(items[:MAX_LINKS_PER_SOURCE])
            if item.permalink
        ]
        lines.append(" · ".join([who, *links]))
    return lines


def nudge_blocks(index: int, nudge: NudgeOut) -> list[Block]:
    """One nudge: what it says, where it came from, and Add on the right.

    Two blocks, not three. Add rides in the section's accessory slot rather
    than a row of its own, so a check you can act on still fits without
    scrolling. There is no dismiss button: sending without adding says the
    same thing, and is recorded on Send.
    """
    label = KIND_LABELS.get(nudge.kind, "Worth adding")
    head: dict[str, Any] = section(f"*{label}* — {nudge.text}")
    if nudge.insert_text:
        head["accessory"] = {
            "type": "button",
            "action_id": f"{ADD_ACTION}:{index}",
            "text": _plain("Add"),
            "value": json.dumps({"nudge": str(nudge.id), "insert": nudge.insert_text})[
                :MAX_BUTTON_VALUE
            ],
        }
    blocks: list[Block] = [head]

    sources = source_lines(nudge.evidence)
    if sources:
        blocks.append(context("\n".join(sources)))
    return blocks


# --- The views ---------------------------------------------------------------


def metadata(
    channel_id: str | None,
    channel_name: str | None,
    *,
    shown: Sequence[str] = (),
    added: Sequence[str] = (),
) -> str:
    """Where the message is going, and which nudges are still unanswered.

    Ids only — never anything the person or their team wrote. `shown` is what
    the check turned up; Add moves an id across to `added`, and whatever is
    still in `shown` when they press Send was read and passed over.
    """
    return json.dumps(
        {
            "c": channel_id or "",
            "n": channel_name or "",
            "s": list(shown),
            "a": list(added),
        }
    )[:MAX_METADATA]


def _metadata(view: View) -> dict[str, Any]:
    try:
        data = json.loads(view.get("private_metadata") or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def read_metadata(view: View) -> tuple[str | None, str | None]:
    data = _metadata(view)
    return (data.get("c") or None), (data.get("n") or None)


def _ids(view: View, key: str) -> list[str]:
    value = _metadata(view).get(key)
    return [str(i) for i in value] if isinstance(value, list) else []


def shown_nudges(view: View) -> list[str]:
    """Nudges the person has seen and not acted on."""
    return _ids(view, "s")


def added_nudges(view: View) -> list[str]:
    return _ids(view, "a")


def mark_added(view: View, nudge_id: str) -> View:
    """Move one nudge from "shown" to "added"."""
    shown = [i for i in shown_nudges(view) if i != nudge_id]
    added = added_nudges(view)
    if nudge_id not in added:
        added.append(nudge_id)
    channel_id, channel_name = read_metadata(view)
    return {
        **view,
        "private_metadata": metadata(channel_id, channel_name, shown=shown, added=added),
    }


def _modal(
    callback_id: str,
    blocks: list[Block],
    *,
    private_metadata: str = "",
    submit: str | None = None,
    close: str = "Close",
) -> View:
    view: View = {
        "type": "modal",
        "callback_id": callback_id,
        "title": _plain(TITLE, MAX_TITLE),
        "close": _plain(close, MAX_TITLE),
        "blocks": blocks,
        "private_metadata": private_metadata,
    }
    if submit:
        view["submit"] = _plain(submit, MAX_TITLE)
    return view


def loading_view(draft: str = "") -> View:
    """Opened straight away, because a `trigger_id` only lasts a few seconds and
    a check takes longer than that.

    It shows the message back rather than a bare spinner, so the wait is spent
    reading something. As plain text, not the editable box: an update replaces
    whatever is in the box, and anything typed in those seconds would be lost.
    """
    blocks: list[Block] = []
    if draft:
        blocks.append(section(f"*Your message*\n{quote(draft)}"))
    blocks.append(context("Checking it against what your team has already said…"))
    return _modal(DRAFT_CALLBACK, blocks, close="Cancel")


def notice_view(text: str) -> View:
    """Something the person has to do first: connect, reconnect, ask an admin."""
    return _modal(DRAFT_CALLBACK, [section(text)])


def draft_view(channel_id: str | None, channel_name: str | None, draft: str = "") -> View:
    """`/remindly` with nothing after it: a box to write in, then Check."""
    return _modal(
        DRAFT_CALLBACK,
        [
            draft_block(draft),
            context("Remindly checks it against what your team has said. Nothing is posted yet."),
        ],
        private_metadata=metadata(channel_id, channel_name),
        submit="Check",
        close="Cancel",
    )


def result_view(
    draft: str,
    result: CheckResult,
    *,
    channel_id: str | None,
    channel_name: str | None,
    revision: int = 0,
) -> View:
    """The check: your message, what it's missing, and Send when you're happy."""
    if result.status == "skipped":
        headline = "That's a quick one — nothing to check. Send it when you're ready."
    elif not result.nudges:
        headline = "*Nothing missing.* Remindly found nothing your team would need added."
    else:
        count = len(result.nudges)
        headline = f"*Remindly found {count} thing{'s' if count > 1 else ''} to check.*"

    blocks: list[Block] = [draft_block(draft, revision), section(headline)]
    for index, nudge in enumerate(result.nudges):
        blocks += nudge_blocks(index, nudge)
    blocks += [
        {
            "type": "actions",
            "block_id": TOOLS_BLOCK,
            "elements": [
                {
                    "type": "button",
                    "action_id": RECHECK_ACTION,
                    "text": _plain("Check again"),
                    "value": "recheck",
                }
            ],
        },
        context(PRIVACY_NOTE),
    ]
    # Slack cuts a button label at 24 characters, and "Send to #engineering-pla"
    # reads like a bug: name the channel only when the whole thing fits.
    named = f"Send to #{channel_name}" if channel_name else ""
    return _modal(
        SEND_CALLBACK,
        blocks,
        private_metadata=metadata(
            channel_id, channel_name, shown=[str(n.id) for n in result.nudges]
        ),
        submit=named if 0 < len(named) <= MAX_TITLE else "Send",
        close="Cancel",
    )


# --- Reading and editing a view that came back -------------------------------


def draft_from_view(view: View) -> str:
    """What's in the message box right now, including anything they typed."""
    values = (view.get("state") or {}).get("values") or {}
    for block_id, actions in values.items():
        if block_id.startswith(DRAFT_BLOCK):
            return str((actions.get(DRAFT_ACTION) or {}).get("value") or "").strip()
    return ""


def _revision(blocks: list[Block]) -> int:
    for block in blocks:
        block_id = str(block.get("block_id") or "")
        if block_id.startswith(DRAFT_BLOCK):
            _, _, number = block_id.partition(":")
            return int(number) if number.isdigit() else 0
    return 0


def with_draft(view: View, draft: str) -> View:
    """The same view with a new message in the box.

    The rest of the view is reused exactly as Slack sent it, which is how the
    nudges survive without being stored anywhere.
    """
    blocks = [dict(b) for b in view.get("blocks") or []]
    revision = _revision(blocks) + 1
    for i, block in enumerate(blocks):
        if str(block.get("block_id") or "").startswith(DRAFT_BLOCK):
            blocks[i] = draft_block(draft, revision)
            break
    return rebuild(view, blocks)


def mark_button(view: View, action_id: str, label: str, *, style: str | None = None) -> View:
    """Flip a button to say what happened ("Added", "Noted")."""
    blocks = [dict(b) for b in view.get("blocks") or []]
    for i, block in enumerate(blocks):
        accessory = block.get("accessory")
        if isinstance(accessory, dict) and accessory.get("action_id") == action_id:
            marked = {**accessory, "text": _plain(label)}
            marked.pop("style", None)
            if style:
                marked["style"] = style
            blocks[i] = {**block, "accessory": marked}
            continue
        if block.get("type") != "actions":
            continue
        elements = [dict(e) for e in block.get("elements") or []]
        changed = False
        for j, element in enumerate(elements):
            if element.get("action_id") == action_id:
                element["text"] = _plain(label)
                element.pop("style", None)
                if style:
                    element["style"] = style
                elements[j] = element
                changed = True
        if changed:
            blocks[i] = {**block, "elements": elements}
    return rebuild(view, blocks)


def rebuild(view: View, blocks: list[Block]) -> View:
    """A view Slack will accept back: only the fields `views.update` allows."""
    out: View = {
        "type": "modal",
        "callback_id": view.get("callback_id") or SEND_CALLBACK,
        "title": view.get("title") or _plain(TITLE, MAX_TITLE),
        "blocks": blocks,
        "private_metadata": view.get("private_metadata") or "",
    }
    for key in ("submit", "close"):
        if view.get(key):
            out[key] = view[key]
    return out


__all__ = [
    "ADD_ACTION",
    "DRAFT_ACTION",
    "DRAFT_BLOCK",
    "DRAFT_CALLBACK",
    "RECHECK_ACTION",
    "SEND_CALLBACK",
    "append_suggestion",
    "draft_block_id",
    "draft_from_view",
    "draft_view",
    "keep_typing",
    "loading_view",
    "mark_button",
    "metadata",
    "next_revision",
    "notice_view",
    "placeholders",
    "quote",
    "read_metadata",
    "rebuild",
    "result_view",
    "source_line",
    "source_lines",
    "with_draft",
]


def draft_block_id(view: View) -> str:
    """The id of the message box in this view, for attaching an inline error."""
    for block in view.get("blocks") or []:
        block_id = str(block.get("block_id") or "")
        if block_id.startswith(DRAFT_BLOCK):
            return block_id
    values = (view.get("state") or {}).get("values") or {}
    for key in values:
        if str(key).startswith(DRAFT_BLOCK):
            return str(key)
    return f"{DRAFT_BLOCK}:0"


def next_revision(view: View) -> int:
    return _revision([dict(b) for b in view.get("blocks") or []]) + 1


def keep_typing(view: View) -> View:
    """The view as it stands, with whatever has been typed kept.

    Every `views.update` redraws the box from `initial_value`, so an edit that
    hasn't been submitted is lost unless it is written back first.
    """
    return with_draft(view, draft_from_view(view))
