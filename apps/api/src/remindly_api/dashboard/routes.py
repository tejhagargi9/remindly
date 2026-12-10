"""What the dashboard reads.

Everything here is scoped to the session cookie. A Discord sign-in can see
more than one workspace — the servers you're in that have Remindly — so a
workspace may be named in the query, and every handler checks it against the
session's own list before reading a row. The one destructive endpoint is
restricted to whoever installed Remindly.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.dashboard.auth import CurrentUser, clear_session_cookie
from remindly_core import dashboard, sessions
from remindly_core.config import Settings
from remindly_core.models import Workspace
from remindly_core.observability import get_logger
from remindly_core.sessions import Session

log = get_logger(__name__)


class WorkspaceOut(BaseModel):
    """One of the workspaces this sign-in may look at."""

    id: uuid.UUID
    name: str
    platform: str


class Me(BaseModel):
    user_id: str
    name: str
    workspace: str
    workspace_id: uuid.UUID
    platform: str
    is_admin: bool
    signed_in_at: datetime
    # Every workspace this session can see, the current one included. One for
    # Slack; for Discord, each server they share with Remindly.
    workspaces: list[WorkspaceOut]
    # Which platforms this session has signed in to, so the dashboard can
    # offer the other one without guessing from the workspace list.
    platforms: list[str]


class TotalsOut(BaseModel):
    checks: int
    skipped: int
    clean: int
    nudged: int
    nudges: int
    added: int
    not_useful: int
    passed_over: int
    acted_on: float
    median_latency_ms: int


class KindOut(BaseModel):
    kind: str
    shown: int
    added: int
    acted_on: float


class DayOut(BaseModel):
    day: datetime
    checks: int
    nudged: int


class OverviewOut(BaseModel):
    workspace: str
    platform: str
    days: int
    members_connected: int
    totals: TotalsOut
    kinds: list[KindOut]
    daily: list[DayOut]


class Wiped(BaseModel):
    wiped: bool
    sessions_ended: int


def create_router(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> APIRouter:
    # Each handler resolves its own session from the request rather than via
    # Depends: this module postpones annotations, so an Annotated[..., Depends]
    # is a string FastAPI resolves against module globals, where `users` — a
    # local built here — does not exist.
    router = APIRouter(prefix="/dashboard", tags=["dashboard"])
    users = CurrentUser(settings, sessionmaker, redis)

    async def workspace_of(
        session: Session, db: AsyncSession, wanted: uuid.UUID | None = None
    ) -> Workspace:
        """The workspace to read, which may be one the session was switched to.

        `wanted` arrives from the query string, so it is never trusted: a
        session may only ever name a workspace it already signed in to.
        """
        if wanted is not None and not session.may_view(wanted):
            raise HTTPException(status_code=403, detail="Not your workspace.")
        workspace = await db.get(Workspace, wanted or session.workspace_id)
        if workspace is None:
            # Wiped underneath them, or the install was removed.
            raise HTTPException(status_code=404, detail="This workspace is gone.")
        return workspace

    async def viewable(session: Session, db: AsyncSession) -> list[WorkspaceOut]:
        ids = session.workspace_ids or (session.workspace_id,)
        rows = (await db.execute(select(Workspace).where(Workspace.id.in_(ids)))).scalars().all()
        return [
            WorkspaceOut(id=w.id, name=w.name, platform=w.platform.value)
            for w in sorted(rows, key=lambda w: w.name.lower())
        ]

    @router.get("/me", response_model=Me)
    async def me(request: Request, workspace: uuid.UUID | None = None) -> Me:
        session = await users(request)
        async with sessionmaker() as db:
            current = await workspace_of(session, db, workspace)
            installer = await dashboard.installed_by(db, current.id)
            choices = await viewable(session, db)
        # Who you are here depends on where "here" is: a session can span
        # Slack and Discord, and you are a different id on each.
        me_here = session.user_id_on(current.platform)
        return Me(
            user_id=me_here or "",
            name=session.name,
            workspace=current.name,
            workspace_id=current.id,
            platform=current.platform.value,
            # Per workspace: installing one server doesn't make you an admin
            # of another you happen to be in.
            is_admin=me_here is not None and installer == me_here,
            signed_in_at=session.started_at,
            workspaces=choices,
            platforms=sorted(p.value for p in session.identities),
        )

    @router.get("/overview", response_model=OverviewOut)
    async def overview(
        request: Request,
        days: int = Query(default=0, ge=0, le=dashboard.MAX_PERIOD_DAYS),
        workspace: uuid.UUID | None = None,
    ) -> OverviewOut:
        """Counts, not content: no draft and no Slack nudge wording is stored.

        `days` of 0 (or none) means the default period.
        """
        session = await users(request)
        async with sessionmaker() as db:
            current = await workspace_of(session, db, workspace)
            data = await dashboard.overview(
                db, current, days=days or settings.dashboard_default_days
            )
        return OverviewOut(
            workspace=data.workspace,
            platform=data.platform,
            days=data.days,
            members_connected=data.members_connected,
            totals=TotalsOut(
                checks=data.totals.checks,
                skipped=data.totals.skipped,
                clean=data.totals.clean,
                nudged=data.totals.nudged,
                nudges=data.totals.nudges,
                added=data.totals.added,
                not_useful=data.totals.not_useful,
                passed_over=data.totals.passed_over,
                acted_on=data.totals.acted_on,
                median_latency_ms=data.totals.median_latency_ms,
            ),
            kinds=[
                KindOut(kind=k.kind.value, shown=k.shown, added=k.added, acted_on=k.acted_on)
                for k in data.kinds
            ],
            daily=[DayOut(day=d.day, checks=d.checks, nudged=d.nudged) for d in data.daily],
        )

    @router.delete("/data", response_model=Wiped)
    async def wipe(
        request: Request, response: Response, workspace: uuid.UUID | None = None
    ) -> Wiped:
        """Delete everything Remindly holds for this workspace.

        The README promises an admin can do this, so it does what it says: the
        workspace row goes and every table referencing it cascades. Everyone
        is signed out, because there is nothing left to be signed in to.
        """
        session = await users.admin(request, workspace)
        target = workspace or session.workspace_id
        async with sessionmaker() as db:
            await dashboard.wipe(db, target)
        ended = await sessions.end_all(redis, target)
        clear_session_cookie(response, settings)
        log.info("dashboard.wiped", workspace_id=str(target), sessions=ended)
        return Wiped(wiped=True, sessions_ended=ended)

    return router


__all__ = [
    "DayOut",
    "KindOut",
    "Me",
    "OverviewOut",
    "TotalsOut",
    "Wiped",
    "WorkspaceOut",
    "create_router",
]
