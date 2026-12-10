"""What a check compares a draft against, and where that comes from.

A piece of `Evidence` is one thing the team said that relates to the draft. It
reaches the judge the same way whatever platform it came from, but the two
sources behind it are not alike:

- **Discord** facts extracted from stored messages (`retrieve.StoredSource`).
- **Slack** messages searched live, as the person running the check, at the
  moment they run it (`remindly_api.slack.search.SlackLiveSource`).

`ephemeral` is what that difference costs the engine, and it is the whole reason
this file exists:

- Results from an ephemeral source are **never cached**. Two members of the same
  workspace see different things in Slack, so one person's evidence is not
  another's, and a shared cache would hand it over.
- Nothing derived from an ephemeral source is **written down**. The nudge row
  keeps its kind, its confidence and a permalink; the text, which paraphrases
  what was found, is not stored. "Nothing from Slack is stored" is a promise on
  the privacy page, so it is enforced here rather than remembered by hand.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from remindly_core.check.classify import Entities
from remindly_core.models import FactKind


@dataclass(frozen=True)
class Evidence:
    """One thing the team said, with where it was said and how well it matches."""

    kind: FactKind
    statement: str
    author: str
    channel_name: str
    sent_at: datetime
    permalink: str | None
    score: float
    # Stored memory only: the fact this came from. A live search has no fact row.
    fact_id: uuid.UUID | None = None

    @property
    def ref(self) -> str:
        """A stable id for this piece of evidence, used to spot two nudges that
        cite the same thing. Facts have an id; a live result has its permalink."""
        if self.fact_id is not None:
            return str(self.fact_id)
        return self.permalink or f"{self.channel_name}:{self.sent_at.timestamp()}"

    def pointer(self) -> dict[str, Any]:
        """What is stored with a nudge: a pointer, never the statement itself.

        For a fact, the id (so deleting the message takes the trail with it). For
        a live result, the permalink alone.
        """
        if self.fact_id is not None:
            return {"fact_id": str(self.fact_id), "permalink": self.permalink}
        return {"permalink": self.permalink}


@dataclass(frozen=True)
class EvidenceQuery:
    """Everything a source gets to work with. One check, one query."""

    draft: str
    entities: Entities
    # The draft's embedding, when the embedding call succeeded. Vector sources
    # fall back to their other searches without it.
    vector: list[float] | None
    channel_external_id: str | None
    limit: int
    now: datetime


class EvidenceSourceError(Exception):
    """The evidence search can't run, and the person has to do something.

    Raised for a missing permission, a token that was taken back or a feature an
    admin has to switch on, never for a search that simply found nothing.
    `hint` is written to be shown to the person who ran the check.
    """

    def __init__(self, reason: str, hint: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.hint = hint


class EvidenceSource(Protocol):
    """Where a check's evidence comes from. One per platform."""

    #: Short name, for logs.
    name: str
    #: True when the evidence is searched live and must not be stored or cached.
    ephemeral: bool
    #: True when `find` uses `query.vector`, so the engine embeds the draft
    #: first. A source with its own search (Slack) sets this False and saves the
    #: call.
    needs_vector: bool

    async def find(self, query: EvidenceQuery) -> list[Evidence]:
        """The best matches for this draft, highest score first, at most
        `query.limit` of them.

        Returns [] when there is nothing to show, including when the search
        degraded (rate limited, timed out): a check with no evidence still runs
        its checklist rules. Raises `EvidenceSourceError` only when the person
        needs to act.
        """
        ...


__all__ = ["Evidence", "EvidenceQuery", "EvidenceSource", "EvidenceSourceError"]
