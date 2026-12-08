"""What the dashboard can show, and the honest limits on it.

Remindly stores no drafts, and for Slack no nudge wording either (see
check/evidence.py). So this is not an activity feed of what people wrote: it
is counts, kinds, and whether a suggestion was taken. That is all the database
holds, and the privacy promise is the reason.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.models import (
    Check,
    Feedback,
    FeedbackAction,
    Install,
    InstallStatus,
    Nudge,
    NudgeKind,
    UserToken,
    Workspace,
)

MAX_PERIOD_DAYS = 365
MAX_ROWS = 200


@dataclass(frozen=True)
class Totals:
    """The headline numbers for a period."""

    checks: int = 0
    skipped: int = 0  # too casual to check
    clean: int = 0  # checked, nothing missing
    nudged: int = 0
    nudges: int = 0
    added: int = 0
    not_useful: int = 0
    passed_over: int = 0
    median_latency_ms: int = 0

    @property
    def acted_on(self) -> float:
        """Share of nudges the author put into their message."""
        return round(self.added / self.nudges, 3) if self.nudges else 0.0


@dataclass(frozen=True)
class KindRow:
    kind: NudgeKind
    shown: int
    added: int

    @property
    def acted_on(self) -> float:
        return round(self.added / self.shown, 3) if self.shown else 0.0


@dataclass(frozen=True)
class DayRow:
    day: datetime
    checks: int
    nudged: int


@dataclass(frozen=True)
class Overview:
    workspace: str
    platform: str
    days: int
    totals: Totals
    kinds: list[KindRow] = field(default_factory=list)
    daily: list[DayRow] = field(default_factory=list)
    members_connected: int = 0


def _since(days: int, now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)) - timedelta(days=days)


def clamp_days(days: int) -> int:
    return max(1, min(days, MAX_PERIOD_DAYS))


def _in_period(workspace_id: uuid.UUID, since: datetime) -> Select[uuid.UUID]:
    return select(Check.id).where(Check.workspace_id == workspace_id, Check.created_at >= since)


async def totals(
    session: AsyncSession, workspace_id: uuid.UUID, *, days: int, now: datetime | None = None
) -> Totals:
    since = _since(days, now)
    checks = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(Check.status == "skipped"),
                func.count().filter(Check.status == "complete"),
                func.count().filter(Check.status == "nudged"),
                func.percentile_cont(0.5).within_group(Check.latency_ms),
            ).where(Check.workspace_id == workspace_id, Check.created_at >= since)
        )
    ).one()

    nudges = (
        await session.execute(
            select(
                # Distinct: the join has a row per feedback, and a nudge can
                # have several (Add, then Not useful, on Discord).
                func.count(func.distinct(Nudge.id)),
                func.count(Feedback.id).filter(Feedback.action == FeedbackAction.ADDED),
                func.count(Feedback.id).filter(Feedback.action == FeedbackAction.NOT_USEFUL),
                func.count(Feedback.id).filter(Feedback.action == FeedbackAction.DISMISSED),
            )
            .select_from(Nudge)
            .outerjoin(Feedback, Feedback.nudge_id == Nudge.id)
            .where(Nudge.check_id.in_(_in_period(workspace_id, since)))
        )
    ).one()

    return Totals(
        checks=checks[0] or 0,
        skipped=checks[1] or 0,
        clean=checks[2] or 0,
        nudged=checks[3] or 0,
        nudges=nudges[0] or 0,
        added=nudges[1] or 0,
        not_useful=nudges[2] or 0,
        passed_over=nudges[3] or 0,
        median_latency_ms=int(checks[4] or 0),
    )


async def by_kind(
    session: AsyncSession, workspace_id: uuid.UUID, *, days: int, now: datetime | None = None
) -> list[KindRow]:
    """Which kinds of nudge people actually take. The feedback loop, visible."""
    rows = (
        await session.execute(
            select(
                Nudge.kind,
                func.count(func.distinct(Nudge.id)),
                func.count(Feedback.id).filter(Feedback.action == FeedbackAction.ADDED),
            )
            .select_from(Nudge)
            .outerjoin(Feedback, Feedback.nudge_id == Nudge.id)
            .where(Nudge.check_id.in_(_in_period(workspace_id, _since(days, now))))
            .group_by(Nudge.kind)
            .order_by(func.count(func.distinct(Nudge.id)).desc())
        )
    ).all()
    return [KindRow(kind=kind, shown=shown or 0, added=added or 0) for kind, shown, added in rows]


async def daily(
    session: AsyncSession, workspace_id: uuid.UUID, *, days: int, now: datetime | None = None
) -> list[DayRow]:
    day = func.date_trunc("day", Check.created_at)
    rows = (
        await session.execute(
            select(day, func.count(), func.count().filter(Check.status == "nudged"))
            .where(Check.workspace_id == workspace_id, Check.created_at >= _since(days, now))
            .group_by(day)
            .order_by(day)
        )
    ).all()
    return [DayRow(day=d, checks=c or 0, nudged=n or 0) for d, c, n in rows]


async def connected_members(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    """Slack only: people who connected their own account, so checks can run as them."""
    return (
        await session.execute(
            select(func.count()).where(
                UserToken.workspace_id == workspace_id,
                UserToken.status == InstallStatus.ACTIVE,
            )
        )
    ).scalar_one()


async def overview(
    session: AsyncSession,
    workspace: Workspace,
    *,
    days: int,
    now: datetime | None = None,
) -> Overview:
    days = clamp_days(days)
    return Overview(
        workspace=workspace.name,
        platform=workspace.platform.value,
        days=days,
        totals=await totals(session, workspace.id, days=days, now=now),
        kinds=await by_kind(session, workspace.id, days=days, now=now),
        daily=await daily(session, workspace.id, days=days, now=now),
        members_connected=await connected_members(session, workspace.id),
    )


async def installed_by(session: AsyncSession, workspace_id: uuid.UUID) -> str | None:
    """Who installed Remindly here. The only "admin" the database knows about."""
    return (
        await session.execute(
            select(Install.installed_by_external_user_id)
            .where(Install.workspace_id == workspace_id, Install.status == InstallStatus.ACTIVE)
            .order_by(Install.installed_at)
            .limit(1)
        )
    ).scalar_one_or_none()


async def wipe(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Delete everything Remindly holds for a workspace, the install included.

    The README promises admins can do this, so it has to be real: the workspace
    row goes, and every table that references it cascades. The app is left
    installed in Slack but disconnected from any data here; installing again
    starts from nothing.
    """
    workspace = await session.get(Workspace, workspace_id)
    if workspace is not None:
        await session.delete(workspace)
        await session.commit()


__all__ = [
    "MAX_PERIOD_DAYS",
    "MAX_ROWS",
    "DayRow",
    "KindRow",
    "Overview",
    "Totals",
    "by_kind",
    "clamp_days",
    "connected_members",
    "daily",
    "installed_by",
    "overview",
    "totals",
    "wipe",
]
