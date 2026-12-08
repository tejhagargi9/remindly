"""What the dashboard reads.

Everything here is scoped to the workspace in the session cookie: there is no
workspace id in any path, so there is nothing to tamper with. The one
destructive endpoint is restricted to whoever installed Remindly.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.dashboard.auth import CurrentUser, clear_session_cookie
from remindly_core import dashboard, sessions
from remindly_core.config import Settings
from remindly_core.models import Workspace
from remindly_core.observability import get_logger
from remindly_core.sessions import Session

log = get_logger(__name__)


class Me(BaseModel):
    user_id: str
    name: str
    workspace: str
    platform: str
    is_admin: bool
    signed_in_at: datetime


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

    async def workspace_of(session: Session, db: AsyncSession) -> Workspace:
        workspace = await db.get(Workspace, session.workspace_id)
        if workspace is None:
            # Wiped underneath them, or the install was removed.
            raise HTTPException(status_code=404, detail="This workspace is gone.")
        return workspace

    @router.get("/me", response_model=Me)
    async def me(request: Request) -> Me:
        session = await users(request)
        async with sessionmaker() as db:
            workspace = await workspace_of(session, db)
            installer = await dashboard.installed_by(db, session.workspace_id)
        return Me(
            user_id=session.external_user_id,
            name=session.name,
            workspace=workspace.name,
            platform=workspace.platform.value,
            is_admin=installer == session.external_user_id,
            signed_in_at=session.started_at,
        )

    @router.get("/overview", response_model=OverviewOut)
    async def overview(
        request: Request,
        days: int = Query(default=0, ge=0, le=dashboard.MAX_PERIOD_DAYS),
    ) -> OverviewOut:
        """Counts, not content: no draft and no Slack nudge wording is stored.

        `days` of 0 (or none) means the default period.
        """
        session = await users(request)
        async with sessionmaker() as db:
            workspace = await workspace_of(session, db)
            data = await dashboard.overview(
                db, workspace, days=days or settings.dashboard_default_days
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
    async def wipe(request: Request, response: Response) -> Wiped:
        """Delete everything Remindly holds for this workspace.

        The README promises an admin can do this, so it does what it says: the
        workspace row goes and every table referencing it cascades. Everyone
        is signed out, because there is nothing left to be signed in to.
        """
        session = await users.admin(request)
        async with sessionmaker() as db:
            await dashboard.wipe(db, session.workspace_id)
        ended = await sessions.end_all(redis, session.workspace_id)
        clear_session_cookie(response, settings)
        log.info("dashboard.wiped", workspace_id=str(session.workspace_id), sessions=ended)
        return Wiped(wiped=True, sessions_ended=ended)

    return router


__all__ = ["DayOut", "KindOut", "Me", "OverviewOut", "TotalsOut", "Wiped", "create_router"]
