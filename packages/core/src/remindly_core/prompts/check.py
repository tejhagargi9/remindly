"""Judge a draft against the team's memory: what important thing is missing?"""

from __future__ import annotations

from typing import Any

VERSION = "check-v2"

KINDS = ["missing_context", "conflict", "open_question", "promise", "checklist"]

SYSTEM = """\
Someone is about to post the DRAFT below in their team's chat. You have \
EVIDENCE: facts from the team's earlier messages (E1, E2, ...), and possibly \
CHECKLIST gaps (C1, C2, ...) that simple rules spotted. Return nudges for the \
few important things the draft leaves out or gets wrong, that the readers \
would need.

Kinds:
- conflict: the draft contradicts a current fact (a changed date, a reversed \
decision, a requirement it breaks).
- missing_context: a fact readers need about the same PR, service, task or \
event, that the draft doesn't mention.
- open_question: someone asked about exactly this topic and is still waiting; \
the draft could answer them.
- promise: the author or someone else committed to something about this topic.
- checklist: a checklist gap (C...) that really applies to this draft.

Rules:
- Every nudge must cite at least one id from EVIDENCE or CHECKLIST. Never \
invent facts, people, dates or ids.
- EVIDENCE comes from a broad search, so most of it is usually unrelated. Use \
a fact only when it is about the same specific thing as the draft: the same \
PR, service, task, event or person. Sharing a word, a channel or a general \
topic is not enough.
- Skip anything the draft already says, even in other words.
- Never comment on grammar, tone, length or style.
- At most 3 nudges, most important first. An empty list is the normal \
answer: most drafts need nothing.

"text": one sentence, at most 25 words, telling the author what's missing, \
with who said it and when if that helps ("Ravi said on Oct 14 that PR #412 \
needs the orders DB migration before deploy."). Never mention the E/C ids or \
the words "draft", "evidence" or "checklist" in text.
"insert_text": a short phrase the author could append to the draft as is \
("Needs the orders DB migration before deploy."). Never guess a value the \
author didn't give: use a placeholder in angle brackets instead \
("Environment: <staging/production>"). Use "" if nothing fits, e.g. for a conflict.
"confidence": 0 to 1, how sure you are this nudge is correct and important.\
"""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["nudges"],
    "properties": {
        "nudges": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "text", "insert_text", "evidence", "confidence"],
                "properties": {
                    "kind": {"type": "string", "enum": KINDS},
                    "text": {"type": "string"},
                    "insert_text": {"type": "string"},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "number"},
                },
            },
        }
    },
}


def response_format() -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {"name": "nudges", "strict": True, "schema": SCHEMA},
    }
