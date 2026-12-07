"""Slack installs and per-member tokens: storing them, finding them, revoking them.

This is the database half of the Slack OAuth flow. The Bolt half lives in
`remindly_api.slack` and translates between Slack's own `Installation` objects
and these functions, so nothing Slack-SDK-shaped reaches the database layer.

Like `workspaces`, every function takes an open session and leaves committing
to the caller.

Rules implemented here:
- Tokens are encrypted before they are stored, always, and only ever decrypted
  through this module.
- One workspace has one active install (the bot) and one token per member.
- Reinstalling updates the install in place and keeps the members' tokens.
- A revoked token is emptied, not just flagged, so nothing usable is left.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.crypto import TokenCipher
from remindly_core.models import Install, InstallStatus, Platform, UserToken, Workspace
from remindly_core.observability import get_logger
from remindly_core.slack_links import missing_scopes
from remindly_core.workspaces import get_workspace

log = get_logger(__name__)

# Shown when Slack doesn't tell us the workspace's name (it always does for a
# normal install, but an org-wide install can leave team_name empty).
UNKNOWN_TEAM_NAME = "Slack workspace"


class SlackInstallError(Exception):
    """The install data from Slack can't be stored as it is."""


@dataclass(frozen=True)
class SlackInstallation:
    """An install as Slack just described it, with tokens still in plain text.

    Built from Slack's OAuth response. `user_token` is the token of the person
    who went through the flow; it is None when they granted bot scopes only.
    """

    team_id: str | None
    team_name: str | None
    enterprise_id: str | None
    enterprise_name: str | None
    is_enterprise_install: bool
    app_id: str | None
    bot_token: str | None
    bot_id: str | None
    bot_user_id: str | None
    bot_scopes: tuple[str, ...]
    user_id: str | None
    user_token: str | None
    user_scopes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SlackInstall:
    """A stored install, with its bot token decrypted for use."""

    workspace_id: uuid.UUID
    team_id: str | None
    team_name: str
    enterprise_id: str | None
    enterprise_name: str | None
    is_enterprise_install: bool
    app_id: str | None
    bot_token: str
    bot_id: str | None
    bot_user_id: str | None
    bot_scopes: list[str] = field(default_factory=list)
    installed_at: datetime | None = None
    installed_by: str | None = None


@dataclass(frozen=True)
class SlackUserToken:
    """One member's stored token, decrypted for use."""

    workspace_id: uuid.UUID
    user_id: str
    token: str
    scopes: list[str] = field(default_factory=list)

    @property
    def missing_scopes(self) -> tuple[str, ...]:
        """Scopes Remindly now needs that this token was never granted."""
        return missing_scopes(self.scopes)


def workspace_external_id(
    *,
    team_id: str | None,
    enterprise_id: str | None,
    is_enterprise_install: bool = False,
) -> str:
    """The id a Slack workspace is stored under.

    Normally the team id. An org-wide install has one token for every workspace
    in the org and no single team, so it is stored under the enterprise id.
    """
    chosen = enterprise_id if is_enterprise_install else team_id
    if not chosen:
        raise SlackInstallError(
            "Slack gave neither a team id nor an enterprise id for this install"
        )
    return chosen


async def save_installation(
    session: AsyncSession,
    cipher: TokenCipher,
    installation: SlackInstallation,
) -> Workspace:
    """Store (or refresh) an install and the token of the person who granted it.

    Idempotent, and safe for the second and third member to connect: the
    workspace and the bot install are updated in place, and only the acting
    member's token is written.
    """
    external_id = workspace_external_id(
        team_id=installation.team_id,
        enterprise_id=installation.enterprise_id,
        is_enterprise_install=installation.is_enterprise_install,
    )
    name = installation.team_name or installation.enterprise_name or UNKNOWN_TEAM_NAME

    workspace = await get_workspace(session, Platform.SLACK, external_id)
    if workspace is None:
        workspace = Workspace(platform=Platform.SLACK, external_id=external_id, name=name)
        session.add(workspace)
        await session.flush()
    else:
        workspace.name = name

    if installation.bot_token:
        await _save_bot(session, cipher, workspace, installation)
    if installation.user_id and installation.user_token:
        await _save_user_token(session, cipher, workspace, installation)

    await session.flush()
    return workspace


async def _save_bot(
    session: AsyncSession,
    cipher: TokenCipher,
    workspace: Workspace,
    installation: SlackInstallation,
) -> None:
    assert installation.bot_token is not None  # checked by the caller
    install = await _active_install(session, workspace.id)
    if install is None:
        install = Install(workspace_id=workspace.id)
        session.add(install)

    install.status = InstallStatus.ACTIVE
    install.revoked_at = None
    install.bot_token_encrypted = cipher.encrypt(installation.bot_token)
    install.scopes = list(installation.bot_scopes)
    install.app_id = installation.app_id
    install.bot_id = installation.bot_id
    install.bot_user_id = installation.bot_user_id
    install.enterprise_id = installation.enterprise_id
    install.enterprise_name = installation.enterprise_name
    install.is_enterprise_install = installation.is_enterprise_install
    # Keep whoever installed it first: later members are connecting, not installing.
    if installation.user_id and not install.installed_by_external_user_id:
        install.installed_by_external_user_id = installation.user_id


async def _save_user_token(
    session: AsyncSession,
    cipher: TokenCipher,
    workspace: Workspace,
    installation: SlackInstallation,
) -> None:
    assert installation.user_id is not None and installation.user_token is not None
    existing = await session.execute(
        select(UserToken).where(
            UserToken.workspace_id == workspace.id,
            UserToken.external_user_id == installation.user_id,
        )
    )
    record = existing.scalar_one_or_none()
    if record is None:
        record = UserToken(workspace_id=workspace.id, external_user_id=installation.user_id)
        session.add(record)

    record.status = InstallStatus.ACTIVE
    record.revoked_at = None
    record.token_encrypted = cipher.encrypt(installation.user_token)
    record.scopes = list(installation.user_scopes)


async def _active_install(session: AsyncSession, workspace_id: uuid.UUID) -> Install | None:
    result = await session.execute(
        select(Install)
        .where(Install.workspace_id == workspace_id, Install.status == InstallStatus.ACTIVE)
        .order_by(Install.installed_at.desc())
    )
    return result.scalars().first()


async def find_install(
    session: AsyncSession,
    cipher: TokenCipher,
    *,
    team_id: str | None,
    enterprise_id: str | None = None,
    is_enterprise_install: bool = False,
) -> SlackInstall | None:
    """The active bot install for a workspace, or None if there isn't a usable one.

    Called on every Slack request to authorize it, so it is one indexed lookup.
    """
    try:
        external_id = workspace_external_id(
            team_id=team_id,
            enterprise_id=enterprise_id,
            is_enterprise_install=is_enterprise_install,
        )
    except SlackInstallError:
        return None

    workspace = await get_workspace(session, Platform.SLACK, external_id)
    if workspace is None:
        return None
    install = await _active_install(session, workspace.id)
    if install is None or install.bot_token_encrypted is None:
        return None

    return SlackInstall(
        workspace_id=workspace.id,
        team_id=None if install.is_enterprise_install else workspace.external_id,
        team_name=workspace.name,
        enterprise_id=install.enterprise_id,
        enterprise_name=install.enterprise_name,
        is_enterprise_install=install.is_enterprise_install,
        app_id=install.app_id,
        bot_token=cipher.decrypt(install.bot_token_encrypted),
        bot_id=install.bot_id,
        bot_user_id=install.bot_user_id,
        bot_scopes=list(install.scopes),
        installed_at=install.installed_at,
        installed_by=install.installed_by_external_user_id,
    )


async def find_user_token(
    session: AsyncSession,
    cipher: TokenCipher,
    *,
    user_id: str,
    team_id: str | None,
    enterprise_id: str | None = None,
    is_enterprise_install: bool = False,
) -> SlackUserToken | None:
    """One member's active token, or None if they haven't connected their account."""
    try:
        external_id = workspace_external_id(
            team_id=team_id,
            enterprise_id=enterprise_id,
            is_enterprise_install=is_enterprise_install,
        )
    except SlackInstallError:
        return None

    result = await session.execute(
        select(UserToken)
        .join(Workspace, Workspace.id == UserToken.workspace_id)
        .where(
            Workspace.platform == Platform.SLACK,
            Workspace.external_id == external_id,
            UserToken.external_user_id == user_id,
            UserToken.status == InstallStatus.ACTIVE,
        )
    )
    record = result.scalar_one_or_none()
    if record is None or record.token_encrypted is None:
        return None
    return SlackUserToken(
        workspace_id=record.workspace_id,
        user_id=record.external_user_id,
        token=cipher.decrypt(record.token_encrypted),
        scopes=list(record.scopes),
    )


async def revoke_user_tokens(
    session: AsyncSession,
    *,
    user_ids: Iterable[str],
    team_id: str | None,
    enterprise_id: str | None = None,
    is_enterprise_install: bool = False,
) -> int:
    """Forget these members' tokens (Slack told us they were revoked)."""
    ids = list(dict.fromkeys(user_ids))
    if not ids:
        return 0
    return await _revoke_user_tokens(
        session,
        user_ids=ids,
        team_id=team_id,
        enterprise_id=enterprise_id,
        is_enterprise_install=is_enterprise_install,
    )


async def revoke_all_user_tokens(
    session: AsyncSession,
    *,
    team_id: str | None,
    enterprise_id: str | None = None,
    is_enterprise_install: bool = False,
) -> int:
    """Forget every member's token in a workspace, keeping the workspace."""
    return await _revoke_user_tokens(
        session,
        user_ids=None,
        team_id=team_id,
        enterprise_id=enterprise_id,
        is_enterprise_install=is_enterprise_install,
    )


async def _revoke_user_tokens(
    session: AsyncSession,
    *,
    user_ids: list[str] | None,
    team_id: str | None,
    enterprise_id: str | None,
    is_enterprise_install: bool,
) -> int:
    """`user_ids=None` means every member of the workspace.

    The token is emptied rather than only marked revoked: there is no reason to
    keep a secret we can never use again.
    """
    try:
        external_id = workspace_external_id(
            team_id=team_id,
            enterprise_id=enterprise_id,
            is_enterprise_install=is_enterprise_install,
        )
    except SlackInstallError:
        return 0

    workspace = await get_workspace(session, Platform.SLACK, external_id)
    if workspace is None:
        return 0

    stmt = update(UserToken).where(
        UserToken.workspace_id == workspace.id,
        UserToken.status == InstallStatus.ACTIVE,
    )
    if user_ids is not None:
        stmt = stmt.where(UserToken.external_user_id.in_(user_ids))

    result = await session.execute(
        stmt.values(
            status=InstallStatus.REVOKED,
            token_encrypted=None,
            scopes=[],
            revoked_at=datetime.now(UTC),
        ).returning(UserToken.id)
    )
    return len(result.all())


async def revoke_install(
    session: AsyncSession,
    *,
    team_id: str | None,
    enterprise_id: str | None = None,
    is_enterprise_install: bool = False,
) -> bool:
    """Forget the bot token for a workspace, keeping the workspace itself.

    Used when Slack revokes the bot token without an uninstall. Stored data is
    untouched; a full uninstall calls `workspaces.remove_workspace` instead.
    """
    try:
        external_id = workspace_external_id(
            team_id=team_id,
            enterprise_id=enterprise_id,
            is_enterprise_install=is_enterprise_install,
        )
    except SlackInstallError:
        return False

    workspace = await get_workspace(session, Platform.SLACK, external_id)
    if workspace is None:
        return False

    result = await session.execute(
        update(Install)
        .where(Install.workspace_id == workspace.id, Install.status == InstallStatus.ACTIVE)
        .values(
            status=InstallStatus.REVOKED,
            bot_token_encrypted=None,
            revoked_at=datetime.now(UTC),
        )
        .returning(Install.id)
    )
    return result.first() is not None
