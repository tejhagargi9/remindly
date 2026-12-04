"""Decide whether a new fact replaces older ones on the same topic."""

from __future__ import annotations

from typing import Any

VERSION = "supersede-v1"

SYSTEM = """\
You keep a team's memory current. You get one NEW fact and a numbered list of \
OLDER facts about a similar topic. Return the numbers of the older facts that \
the new fact replaces: it changes, corrects, cancels or completes them, so \
they are no longer true.

Do not return an older fact that is only related, or that is still true \
alongside the new one. If none are replaced, return an empty list.\
"""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["replaces"],
    "properties": {"replaces": {"type": "array", "items": {"type": "integer"}}},
}


def response_format() -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {"name": "supersede", "strict": True, "schema": SCHEMA},
    }
