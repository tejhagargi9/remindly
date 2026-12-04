"""Steps 6-7: the LLM judge, then ranking.

One model call sees the draft, the evidence and the checklist gaps and returns
nudges as strict JSON. Ranking then drops anything that doesn't cite real
evidence, is below the confidence threshold or repeats another nudge, and keeps
the best few.

A check is interactive, so the judge never waits long: if the main model is
rate limited or slow it falls back to the smaller model, and if that fails too
the rule-based checklist gaps are shown on their own.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from remindly_core import llm
from remindly_core.check.retrieve import Evidence
from remindly_core.check.rules import ChecklistGap
from remindly_core.config import Settings
from remindly_core.models import NudgeKind
from remindly_core.observability import get_logger
from remindly_core.prompts import check as check_prompt
from remindly_core.redact import redact

log = get_logger(__name__)

JUDGE_MAX_TOKENS = 1200
# Confidence given to rule gaps shown without the judge (rules are conservative).
RULE_ONLY_CONFIDENCE = 0.7


@dataclass(frozen=True)
class Candidate:
    kind: NudgeKind
    text: str
    insert_text: str
    confidence: float
    evidence: list[Evidence] = field(default_factory=list)
    gaps: list[ChecklistGap] = field(default_factory=list)


@dataclass
class JudgeOutcome:
    candidates: list[Candidate]
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    fallback: str | None = None  # None, "small_model" or "rules_only"


def build_prompt(
    draft: str,
    *,
    channel_name: str | None,
    message_type: str,
    evidence: list[Evidence],
    gaps: list[ChecklistGap],
    now: datetime,
) -> str:
    lines = [
        f"Today: {now:%a %Y-%m-%d}",
        f"Channel: #{channel_name}" if channel_name else "Channel: (unknown)",
        f"Message type: {message_type}",
        "",
        "DRAFT:",
        redact(draft),
        "",
        "EVIDENCE:",
    ]
    if evidence:
        for i, e in enumerate(evidence, 1):
            lines.append(
                f"E{i} [{e.kind.value}] {e.author} in #{e.channel_name}, "
                f"{e.sent_at:%a %Y-%m-%d}: {redact(e.statement)}"
            )
    else:
        lines.append("(none)")
    lines += ["", "CHECKLIST:"]
    if gaps:
        lines += [f"C{i} [{g.field}] {g.text}" for i, g in enumerate(gaps, 1)]
    else:
        lines.append("(none)")
    return "\n".join(lines)


_ID = re.compile(r"^([EC])(\d+)$")
# Ids the model sometimes leaves in the text despite the prompt: "(E1)", "(C1, E2)".
_ID_MENTION = re.compile(r"\s*\((?:\s*[EC]\d+\s*,?)+\)")


def clean_text(text: str) -> str:
    return _ID_MENTION.sub("", text).strip()


def parse(raw: str, evidence: list[Evidence], gaps: list[ChecklistGap]) -> list[Candidate]:
    """Validate the judge's JSON. Nudges citing no real evidence are dropped."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise llm.LLMError(f"Judge returned invalid JSON: {exc}") from exc
    out: list[Candidate] = []
    for item in data.get("nudges", []) if isinstance(data, dict) else []:
        try:
            kind = NudgeKind(item["kind"])
            text = clean_text(str(item["text"]))
            insert_text = str(item.get("insert_text") or "").strip()
            confidence = min(max(float(item["confidence"]), 0.0), 1.0)
            ids = [str(i).strip().upper() for i in item["evidence"]]
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        cited_evidence: list[Evidence] = []
        cited_gaps: list[ChecklistGap] = []
        for ref in ids:
            match = _ID.match(ref)
            if not match:
                continue
            index = int(match.group(2)) - 1
            if match.group(1) == "E" and 0 <= index < len(evidence):
                cited_evidence.append(evidence[index])
            elif match.group(1) == "C" and 0 <= index < len(gaps):
                cited_gaps.append(gaps[index])
        if not text or not (cited_evidence or cited_gaps):
            continue  # evidence is required: an uncited nudge may be invented
        out.append(
            Candidate(kind, text[:400], insert_text[:300], confidence, cited_evidence, cited_gaps)
        )
    return out


def rules_only(gaps: list[ChecklistGap]) -> list[Candidate]:
    return [
        Candidate(NudgeKind.CHECKLIST, g.text, g.insert_hint, RULE_ONLY_CONFIDENCE, gaps=[g])
        for g in gaps
    ]


async def judge(
    settings: Settings,
    draft: str,
    *,
    channel_name: str | None,
    message_type: str,
    evidence: list[Evidence],
    gaps: list[ChecklistGap],
    now: datetime,
) -> JudgeOutcome:
    prompt = build_prompt(
        draft,
        channel_name=channel_name,
        message_type=message_type,
        evidence=evidence,
        gaps=gaps,
        now=now,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": check_prompt.SYSTEM},
        {"role": "user", "content": prompt},
    ]
    attempts: list[tuple[str, str | None]] = [(settings.llm_judge_model, None)]
    if settings.llm_classify_model != settings.llm_judge_model:
        attempts.append((settings.llm_classify_model, "small_model"))

    for model, fallback in attempts:
        try:
            completion = await llm.complete(
                settings,
                "judge",
                messages,
                model=model,
                max_tokens=JUDGE_MAX_TOKENS,
                max_wait=settings.check_llm_max_wait_seconds,
                request_timeout=settings.check_llm_timeout_seconds,
                response_format=check_prompt.response_format(),
                reasoning_effort="low",
                metadata={"prompt_version": check_prompt.VERSION},
            )
            candidates = parse(completion.text, evidence, gaps)
        except llm.LLMError as exc:
            log.warning("check.judge_failed", model=model, error=str(exc))
            continue
        return JudgeOutcome(
            candidates,
            model=completion.model,
            input_tokens=completion.input_tokens,
            output_tokens=completion.output_tokens,
            cost_usd=completion.cost_usd,
            fallback=fallback,
        )
    return JudgeOutcome(rules_only(gaps), fallback="rules_only")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def rank(
    candidates: list[Candidate],
    *,
    threshold: float,
    max_nudges: int,
    quiet_kinds: set[NudgeKind],
) -> list[Candidate]:
    """Best few nudges: confident, cited, not a duplicate, not a kind this user mutes."""
    kept: list[Candidate] = []
    seen_text: set[str] = set()
    seen_evidence: set[frozenset[str]] = set()
    for c in sorted(candidates, key=lambda c: c.confidence, reverse=True):
        if c.confidence < threshold or c.kind in quiet_kinds:
            continue
        key = _norm(c.text)
        refs = frozenset([str(e.fact_id) for e in c.evidence] + [g.field for g in c.gaps])
        if key in seen_text or refs in seen_evidence:
            continue
        seen_text.add(key)
        seen_evidence.add(refs)
        kept.append(c)
        if len(kept) == max_nudges:
            break
    return kept
