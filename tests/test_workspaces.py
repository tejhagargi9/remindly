"""Install, uninstall and allow-list rules (remindly_core.workspaces)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.models import (
    Channel,
    Fact,
    FactKind,
    Install,
    InstallStatus,
    Message,
    Platform,
    Thread,
    Workspace,
)
from remindly_core.workspaces import (
    ChannelInfo,
    delete_channel,
    get_workspace,
    list_channels,
    reconcile_workspaces,
    record_install,
    remove_workspace,
    set_allowed_channels,
)

pytestmark = pytest.mark.integration

D = Platform.DISCORD
CHANNELS = [
    ChannelInfo("c1", "payments"),
    ChannelInfo("c2", "db-changes"),
    ChannelInfo("c3", "random"),
]


async def _install(session: AsyncSession, guild: str = "g1") -> Workspace:
    return await record_install(
        session, platform=D, external_id=guild, name="Acme", channels=CHANNELS
    )


async def _count(session: AsyncSession, model: type, *where: object) -> int:
    stmt = select(func.count()).select_from(model)
    for w in where:
        stmt = stmt.where(w)  # type: ignore[arg-type]
    return (await session.execute(stmt)).scalar_one()


async def _store_message_with_fact(session: AsyncSession, ws: Workspace, ch: Channel) -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    thread = Thread(workspace_id=ws.id, channel_id=ch.id, started_at=now, last_message_at=now)
    session.add(thread)
    await session.flush()
    msg = Message(
        workspace_id=ws.id,
        channel_id=ch.id,
        thread_id=thread.id,
        external_id=f"m-{ch.external_id}",
        author_external_id="u1",
        author_name="Ravi",
        content="Retries need migration 0087 first.",
        sent_at=now,
    )
    session.add(msg)
    await session.flush()
    session.add(
        Fact(
            workspace_id=ws.id,
            thread_id=thread.id,
            source_message_id=msg.id,
            kind=FactKind.REQUIREMENT,
            statement="Retries need migration 0087 first.",
            confidence=0.9,
            prompt_version="test",
        )
    )
    await session.flush()


async def test_install_records_workspace_and_channels_not_allowed(session: AsyncSession) -> None:
    ws = await _install(session)
    channels = await list_channels(session, ws)
    assert [c.name for c in channels] == ["db-changes", "payments", "random"]
    assert not any(c.is_allowed for c in channels)
    assert await _count(session, Install, Install.workspace_id == ws.id) == 1


async def test_install_is_idempotent(session: AsyncSession) -> None:
    ws = await _install(session)
    again = await record_install(
        session,
        platform=D,
        external_id="g1",
        name="Acme Inc",
        channels=[ChannelInfo("c1", "payments-v2"), ChannelInfo("c4", "launch")],
    )
    assert again.id == ws.id
    assert again.name == "Acme Inc"
    assert await _count(session, Install, Install.workspace_id == ws.id) == 1
    names = {c.external_id: c.name for c in await list_channels(session, ws)}
    # Renamed, added, and channels gone from Discord removed.
    assert names == {"c1": "payments-v2", "c4": "launch"}


async def test_allow_list_add_and_remove(session: AsyncSession) -> None:
    ws = await _install(session)
    change = await set_allowed_channels(session, ws, ["c1", "c2"])
    assert {c.external_id for c in change.added} == {"c1", "c2"}
    assert change.removed == []

    change = await set_allowed_channels(session, ws, ["c2", "c3"])
    assert {c.external_id for c in change.added} == {"c3"}
    assert {c.external_id for c in change.removed} == {"c1"}
    assert {c.external_id for c in change.allowed} == {"c2", "c3"}


async def test_removing_a_channel_from_the_list_forgets_its_data(session: AsyncSession) -> None:
    ws = await _install(session)
    await set_allowed_channels(session, ws, ["c1", "c2"])
    channels = {c.external_id: c for c in await list_channels(session, ws)}
    await _store_message_with_fact(session, ws, channels["c1"])
    await _store_message_with_fact(session, ws, channels["c2"])

    await set_allowed_channels(session, ws, ["c2"])
    session.expunge_all()

    assert await _count(session, Message, Message.channel_id == channels["c1"].id) == 0
    assert await _count(session, Thread, Thread.channel_id == channels["c1"].id) == 0
    # The other channel is untouched.
    assert await _count(session, Message, Message.channel_id == channels["c2"].id) == 1
    assert await _count(session, Fact, Fact.workspace_id == ws.id) == 1


async def test_unknown_channel_ids_are_reported_not_stored(session: AsyncSession) -> None:
    ws = await _install(session)
    change = await set_allowed_channels(session, ws, ["c1", "not-a-channel"])
    assert change.unknown_ids == ["not-a-channel"]
    assert {c.external_id for c in change.allowed} == {"c1"}


async def test_deleted_channel_takes_its_data_with_it(session: AsyncSession) -> None:
    ws = await _install(session)
    await set_allowed_channels(session, ws, ["c1"])
    channel = next(c for c in await list_channels(session, ws) if c.external_id == "c1")
    await _store_message_with_fact(session, ws, channel)

    await delete_channel(session, ws, "c1")
    session.expunge_all()
    assert await _count(session, Channel, Channel.id == channel.id) == 0
    assert await _count(session, Message, Message.workspace_id == ws.id) == 0
    assert await _count(session, Fact, Fact.workspace_id == ws.id) == 0


async def test_uninstall_wipes_the_workspace(session: AsyncSession) -> None:
    ws = await _install(session)
    await set_allowed_channels(session, ws, ["c1"])
    channel = next(c for c in await list_channels(session, ws) if c.external_id == "c1")
    await _store_message_with_fact(session, ws, channel)

    assert await remove_workspace(session, D, "g1") is True
    session.expunge_all()
    assert await get_workspace(session, D, "g1") is None
    for model in (Install, Channel, Thread, Message, Fact):
        assert await _count(session, model) == 0, model.__name__
    assert await remove_workspace(session, D, "g1") is False


async def test_reinstall_after_uninstall_starts_fresh(session: AsyncSession) -> None:
    ws = await _install(session)
    await set_allowed_channels(session, ws, ["c1"])
    await remove_workspace(session, D, "g1")
    session.expunge_all()

    ws2 = await _install(session)
    assert ws2.id != ws.id
    assert not any(c.is_allowed for c in await list_channels(session, ws2))
    install = (
        await session.execute(select(Install).where(Install.workspace_id == ws2.id))
    ).scalar_one()
    assert install.status == InstallStatus.ACTIVE


async def test_reconcile_removes_only_missing_workspaces(session: AsyncSession) -> None:
    await _install(session, "g1")
    await _install(session, "g2")
    await record_install(session, platform=Platform.SLACK, external_id="g3", name="S", channels=[])

    removed = await reconcile_workspaces(session, D, ["g2"])
    assert removed == ["g1"]
    assert await get_workspace(session, D, "g2") is not None
    # Other platforms are never touched.
    assert await get_workspace(session, Platform.SLACK, "g3") is not None
