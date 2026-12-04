"""Installs, uninstalls and the channel allow-list, independent of any chat platform.

The Discord bot calls this now; the Slack app and the dashboard will reuse it.
Every function takes an open session and leaves committing to the caller.

Privacy rules implemented here:
- New channels are never readable until an admin allows them.
- Removing Remindly from a workspace deletes everything stored for it.
- Taking a channel off the allow-list deletes what was stored from it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.models import (
    Channel,
    Install,
    InstallStatus,
    Message,
    Platform,
    Thread,
    Workspace,
)

# Stored for a new channel whose name the platform won't tell us.
UNKNOWN_CHANNEL_NAME = "hidden channel"


@dataclass(frozen=True)
class ChannelInfo:
    """A channel as the platform reports it.

    `name` is None when the platform hides it (e.g. Discord hides the names of
    channels the bot can't view). Existing names are then kept, not overwritten.
    """

    external_id: str
    name: str | None


@dataclass
class AllowListChange:
    allowed: list[Channel] = field(default_factory=list)  # all channels now allowed
    added: list[Channel] = field(default_factory=list)
    removed: list[Channel] = field(default_factory=list)  # their stored data was deleted
    unknown_ids: list[str] = field(default_factory=list)  # not channels of this workspace


async def get_workspace(
    session: AsyncSession, platform: Platform, external_id: str
) -> Workspace | None:
    result = await session.execute(
        select(Workspace).where(
            Workspace.platform == platform, Workspace.external_id == external_id
        )
    )
    return result.scalar_one_or_none()


async def record_install(
    session: AsyncSession,
    *,
    platform: Platform,
    external_id: str,
    name: str,
    channels: Iterable[ChannelInfo],
    installed_by: str | None = None,
    scopes: Iterable[str] = (),
) -> Workspace:
    """Remindly was added to a workspace (or we're catching up on startup).

    Idempotent: calling it again updates names and channels and keeps one active
    install.
    """
    workspace = await get_workspace(session, platform, external_id)
    if workspace is None:
        workspace = Workspace(platform=platform, external_id=external_id, name=name)
        session.add(workspace)
        await session.flush()
    else:
        workspace.name = name

    active = await session.execute(
        select(Install).where(
            Install.workspace_id == workspace.id, Install.status == InstallStatus.ACTIVE
        )
    )
    install = active.scalars().first()
    if install is None:
        session.add(
            Install(
                workspace_id=workspace.id,
                status=InstallStatus.ACTIVE,
                installed_by_external_user_id=installed_by,
                scopes=list(scopes),
            )
        )
    elif installed_by and not install.installed_by_external_user_id:
        install.installed_by_external_user_id = installed_by

    await sync_channels(session, workspace, channels)
    return workspace


async def remove_workspace(session: AsyncSession, platform: Platform, external_id: str) -> bool:
    """Remindly was removed: delete everything stored for the workspace.

    Returns whether anything was deleted. The database cascades the delete to
    installs, channels, threads, messages, facts and embeddings.
    """
    result = await session.execute(
        delete(Workspace)
        .where(Workspace.platform == platform, Workspace.external_id == external_id)
        .returning(Workspace.id)
    )
    return result.first() is not None


async def reconcile_workspaces(
    session: AsyncSession, platform: Platform, present_external_ids: Iterable[str]
) -> list[str]:
    """Delete workspaces Remindly was removed from while it was offline.

    `present_external_ids` must be the complete list of workspaces the app is
    in right now. Returns the external ids that were deleted.
    """
    present = set(present_external_ids)
    result = await session.execute(
        select(Workspace.external_id).where(Workspace.platform == platform)
    )
    gone = [ext_id for ext_id in result.scalars() if ext_id not in present]
    for ext_id in gone:
        await remove_workspace(session, platform, ext_id)
    return gone


async def list_channels(session: AsyncSession, workspace: Workspace) -> list[Channel]:
    result = await session.execute(
        select(Channel).where(Channel.workspace_id == workspace.id).order_by(Channel.name)
    )
    return list(result.scalars())


async def sync_channels(
    session: AsyncSession, workspace: Workspace, channels: Iterable[ChannelInfo]
) -> None:
    """Make stored channels match the platform's full channel list.

    New channels are added (not allowed), renamed channels are updated, and
    channels that no longer exist are deleted along with their stored data.
    """
    incoming = {c.external_id: c for c in channels}
    existing = {c.external_id: c for c in await list_channels(session, workspace)}

    for ext_id, info in incoming.items():
        channel = existing.get(ext_id)
        if channel is None:
            session.add(
                Channel(
                    workspace_id=workspace.id,
                    external_id=ext_id,
                    name=info.name or UNKNOWN_CHANNEL_NAME,
                )
            )
        elif info.name is not None and channel.name != info.name:
            channel.name = info.name

    gone = [c.id for ext_id, c in existing.items() if ext_id not in incoming]
    if gone:
        await session.execute(delete(Channel).where(Channel.id.in_(gone)))
    await session.flush()


async def upsert_channel(session: AsyncSession, workspace: Workspace, info: ChannelInfo) -> None:
    """A channel was created or renamed."""
    result = await session.execute(
        select(Channel).where(
            Channel.workspace_id == workspace.id, Channel.external_id == info.external_id
        )
    )
    channel = result.scalar_one_or_none()
    if channel is None:
        session.add(
            Channel(
                workspace_id=workspace.id,
                external_id=info.external_id,
                name=info.name or UNKNOWN_CHANNEL_NAME,
            )
        )
    elif info.name is not None:
        channel.name = info.name
    await session.flush()


async def delete_channel(session: AsyncSession, workspace: Workspace, external_id: str) -> None:
    """A channel was deleted on the platform: delete it and everything stored from it."""
    await session.execute(
        delete(Channel).where(
            Channel.workspace_id == workspace.id, Channel.external_id == external_id
        )
    )


async def forget_channel_data(session: AsyncSession, channel: Channel) -> None:
    """Delete messages and threads stored from a channel (facts cascade with messages)."""
    await session.execute(delete(Message).where(Message.channel_id == channel.id))
    await session.execute(delete(Thread).where(Thread.channel_id == channel.id))
    channel.backfill_cursor = None
    channel.backfill_completed_at = None


async def set_allowed_channels(
    session: AsyncSession, workspace: Workspace, allowed_external_ids: Iterable[str]
) -> AllowListChange:
    """Replace the allow-list. Channels taken off it are forgotten."""
    wanted = set(allowed_external_ids)
    channels = await list_channels(session, workspace)
    known = {c.external_id for c in channels}
    change = AllowListChange(unknown_ids=sorted(wanted - known))

    for channel in channels:
        should_allow = channel.external_id in wanted
        if should_allow and not channel.is_allowed:
            channel.is_allowed = True
            change.added.append(channel)
        elif not should_allow and channel.is_allowed:
            channel.is_allowed = False
            await forget_channel_data(session, channel)
            change.removed.append(channel)
        if channel.is_allowed:
            change.allowed.append(channel)

    await session.flush()
    return change
