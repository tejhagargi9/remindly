"""Extract facts worth remembering from one conversation."""

from __future__ import annotations

from typing import Any

VERSION = "extract-v2"

KINDS = ["decision", "requirement", "promise", "question", "pull_request", "deadline", "other"]

SYSTEM = """\
You read one conversation from a team's chat and record the facts a teammate \
would need to know before posting about the same topic later.

Record:
- decision: something the team decided or changed ("we're moving launch to the 18th").
- requirement: a dependency, rule or constraint \
("anything touching payments needs migration 0087 first").
- promise: someone committed to do something ("I'll send the API docs to Dana this week").
- question: a question that is still unanswered by the end of this conversation.
- pull_request: the state or needs of a specific PR (opened, blocked, needs review, merged).
- deadline: a date or time something is due.
- other: any other durable fact that would change what someone writes (rare).

Do not record greetings, jokes, small talk, opinions that led to no decision, \
questions answered later in the conversation, or anything only true for a few minutes.

Write each statement so it stands alone: name the people, PRs, services and \
dates involved. When a relative date ("Thursday", "tomorrow") can be worked out \
from the message dates, write the absolute date, reading weekdays from the \
Calendar line, never computing them yourself. Never invent details that are \
not in the conversation. Text shown as [redacted] was removed on purpose; do \
not guess it.

"source" is the number of the one message that best proves the fact. \
"confidence" is how sure you are the fact is real and still current (0 to 1).

If nothing is worth recording, return an empty list. Most casual conversations \
have no facts.\
"""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["facts"],
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "statement", "source", "entities", "confidence"],
                "properties": {
                    "kind": {"type": "string", "enum": KINDS},
                    "statement": {"type": "string"},
                    "source": {"type": "integer"},
                    "confidence": {"type": "number"},
                    "entities": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["prs", "services", "people", "dates"],
                        "properties": {
                            "prs": {"type": "array", "items": {"type": "string"}},
                            "services": {"type": "array", "items": {"type": "string"}},
                            "people": {"type": "array", "items": {"type": "string"}},
                            "dates": {"type": "array", "items": {"type": "string"}},
                        },
                    },
                },
            },
        }
    },
}


def response_format() -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {"name": "facts", "strict": True, "schema": SCHEMA},
    }
