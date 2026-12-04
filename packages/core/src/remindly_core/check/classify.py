"""Steps 1-3 of a check: skip casual drafts, name the message type, find entities.

All rule-based (no model call), so they cost nothing and take ~1 ms. The judge
model decides what actually matters; these steps only route and narrow.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Drafts shorter than this are skipped unless they mention something concrete
# (a PR, an issue, a link): "PR #412 is up" is short but worth checking.
MIN_CHARS = 25

_CASUAL = re.compile(
    r"^(?:ok(?:ay)?|k+|kk|thanks?(?: (?:a lot|so much|all|everyone))?|thank you|thx|ty|"
    r"cool|nice|great|awesome|perfect|lol|lmao|haha+|yes|yep|yeah|yup|no|nope|sure|"
    r"done|np|no problem|on my way|omw|brb|gm|gn|good (?:morning|night|evening|afternoon)|"
    r"hi|hello|hey|hiya|bye|see you|welcome|congrats?|congratulations|\+1|same|agreed)"
    r"(?:\s+(?:all|everyone|team|guys|folks))?[\s!.?]*$",
    re.IGNORECASE,
)

_PR = re.compile(
    r"github\.com/[\w.-]+/[\w.-]+/pull/(\d+)"
    r"|gitlab\.com/[\w./-]+/-/merge_requests/(\d+)"
    r"|\b(?:PR|MR|pull request|merge request)\s*#?\s*(\d{1,6})\b"
    r"|(?<![\w/])#(\d{1,6})\b",
    re.IGNORECASE,
)
_ISSUE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,6})\b")
_URL = re.compile(r"https?://\S+")

# Ordered: the first matching type wins.
_TYPES: list[tuple[str, re.Pattern[str]]] = [
    (
        "pr_update",
        re.compile(
            r"\b(?:PR|MR|pull request|merge request|review|reviewed|merged?|approve[ds]?|"
            r"rebase[ds]?)\b|github\.com/\S+/pull/",
            re.I,
        ),
    ),
    (
        "deploy_notice",
        re.compile(
            r"\b(?:deploy(?:ed|ing|ment)?|releas(?:e|ed|ing)|ship(?:ped|ping)?|"
            r"roll(?:ed|ing)? ?out|rollback|hotfix|go(?:ing)? live|launch(?:ed|ing)?)\b",
            re.I,
        ),
    ),
    (
        "bug_report",
        re.compile(
            r"\b(?:bug|error|crash(?:ed|es|ing)?|broken|fails?|failing|failed|exception|"
            r"500|outage|down|incident|regression)\b",
            re.I,
        ),
    ),
    (
        "handoff",
        re.compile(
            r"\b(?:hand(?:ing)? ?off|handover|taking over|take over|ooo|out of office|on leave|"
            r"away until|covering for|pass(?:ing)? (?:this|it) (?:on|to))\b",
            re.I,
        ),
    ),
    (
        "client_update",
        re.compile(r"\b(?:client|customer|stakeholder|invoice|contract)s?\b", re.I),
    ),
]


@dataclass(frozen=True)
class Entities:
    prs: list[str] = field(default_factory=list)  # digits only, e.g. "412"
    issues: list[str] = field(default_factory=list)  # e.g. "PAY-123"
    urls: list[str] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.prs or self.issues or self.urls)


def normalize(draft: str) -> str:
    return " ".join(draft.split())


def find_entities(draft: str) -> Entities:
    prs = sorted({next(g for g in m.groups() if g) for m in _PR.finditer(draft)}, key=int)
    issues = sorted({m.group(1) for m in _ISSUE.finditer(draft)})
    urls = [m.group(0).rstrip(").,>") for m in _URL.finditer(draft)]
    return Entities(prs=prs, issues=issues, urls=urls)


def skip_reason(draft: str, entities: Entities) -> str | None:
    """Why this draft isn't worth checking, or None to check it."""
    text = normalize(draft)
    if not text:
        return "empty"
    if not any(ch.isalnum() for ch in text):
        return "casual"  # emoji / punctuation only
    if _CASUAL.match(text):
        return "casual"
    if len(text) < MIN_CHARS and not entities.any:
        return "too_short"
    return None


def message_type(draft: str) -> str:
    for name, pattern in _TYPES:
        if pattern.search(draft):
            return name
    if draft.rstrip().endswith("?"):
        return "question"
    return "general"
