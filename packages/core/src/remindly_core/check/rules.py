"""Step 5: checklist gaps that simple rules can detect.

Gaps are handed to the judge as candidate nudges it may cite (C1, C2, ...), so
the model can drop one that doesn't fit. If the judge is unavailable they're
shown directly, which is why each rule is deliberately conservative.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from remindly_core.check.classify import Entities

_ATTACHMENT_WORDS = re.compile(
    r"\b(?:attached|attachment|see (?:the )?(?:screenshot|file|image|doc)|screenshot below|"
    r"enclosed|find (?:it|them) (?:below|attached))\b",
    re.I,
)
_ENVIRONMENT = re.compile(
    r"\b(?:prod(?:uction)?|staging|stage|stg|dev(?:elopment)?|qa|uat|preview|sandbox|"
    r"test(?:ing)? env(?:ironment)?|live)\b",
    re.I,
)
_DEPLOY_ACTION = re.compile(r"\b(?:deploy(?:ed|ing)?|roll(?:ed|ing)? ?out|rollback|hotfix)\b", re.I)


@dataclass(frozen=True)
class ChecklistGap:
    field: str  # stable id, stored as nudge evidence
    text: str  # the nudge shown to the user
    insert_hint: str  # placeholder for the "Add" button


def find_gaps(
    draft: str, message_type: str, entities: Entities, *, has_attachments: bool
) -> list[ChecklistGap]:
    gaps: list[ChecklistGap] = []
    if message_type == "pr_update" and not entities.prs and not entities.urls:
        gaps.append(
            ChecklistGap(
                "pr_link",
                "Which PR? Add the PR number or link so people can find it.",
                "PR: <link>",
            )
        )
    if _ATTACHMENT_WORDS.search(draft) and not has_attachments and not entities.urls:
        gaps.append(
            ChecklistGap(
                "attachment",
                "You mention an attachment, but nothing is attached.",
                "",
            )
        )
    if (
        message_type == "deploy_notice"
        and _DEPLOY_ACTION.search(draft)
        and not _ENVIRONMENT.search(draft)
    ):
        gaps.append(
            ChecklistGap(
                "environment",
                "Which environment is this deploy for (staging or production)?",
                "Environment: <staging/production>",
            )
        )
    return gaps
