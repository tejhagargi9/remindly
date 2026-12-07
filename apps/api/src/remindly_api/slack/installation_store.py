"""Bolt's installation store, backed by Postgres.

This is a translation layer and nothing more: it turns Slack's `Installation`
and `Bot` objects into calls on `remindly_core.slack_installs`, so the database
layer stays free of Slack-SDK types.

Bolt calls `async_find_bot` on every incoming request to authorize it.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from slack_sdk.oauth.installation_store.async_installation_store import AsyncInstallationStore
from slack_sdk.oauth.installation_store.models.bot import Bot
from slack_sdk.oauth.installation_store.models.installation import Installation
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_core import slack_installs
from remindly_core.crypto import TokenCipher
from remindly_core.db import session_scope
from remindly_core.models import Platform
from remindly_core.observability import get_logger
from remindly_core.slack_installs import SlackInstallation
from remindly_core.workspaces import remove_workspace

log = get_logger(__name__)


def _scopes(value: str | Sequence[str] | None) -> tuple[str, ...]:
    """Slack sends scopes as a comma-separated string; the SDK may hand back either."""
    if not value:
        return ()
    if isinstance(value, str):
        return tuple(scope for scope in (s.strip() for s in value.split(",")) if scope)
    return tuple(value)


class PostgresInstallationStore(AsyncInstallationStore):
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        cipher: TokenCipher,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._cipher = cipher

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(__name__)

    # --- Saving --------------------------------------------------------------

    async def async_save(self, installation: Installation) -> None:
        data = SlackInstallation(
            team_id=installation.team_id,
            team_name=installation.team_name,
            enterprise_id=installation.enterprise_id,
            enterprise_name=installation.enterprise_name,
            is_enterprise_install=bool(installation.is_enterprise_install),
            app_id=installation.app_id,
            bot_token=installation.bot_token,
            bot_id=installation.bot_id,
            bot_user_id=installation.bot_user_id,
            bot_scopes=_scopes(installation.bot_scopes),
            user_id=installation.user_id,
            user_token=installation.user_token,
            user_scopes=_scopes(installation.user_scopes),
        )
        async with session_scope(self._sessionmaker) as session:
            await slack_installs.save_installation(session, self._cipher, data)
        log.info(
            "slack.installation_saved",
            team_id=installation.team_id,
            enterprise_id=installation.enterprise_id,
            user_id=installation.user_id,
            # Whether this person connected their own account, not the token itself.
            user_token_granted=bool(installation.user_token),
        )

    async def async_save_bot(self, bot: Bot) -> None:
        """Called when only the bot half changes (for instance token rotation)."""
        data = SlackInstallation(
            team_id=bot.team_id,
            team_name=bot.team_name,
            enterprise_id=bot.enterprise_id,
            enterprise_name=bot.enterprise_name,
            is_enterprise_install=bool(bot.is_enterprise_install),
            app_id=bot.app_id,
            bot_token=bot.bot_token,
            bot_id=bot.bot_id,
            bot_user_id=bot.bot_user_id,
            bot_scopes=_scopes(bot.bot_scopes),
            user_id=None,
            user_token=None,
        )
        async with session_scope(self._sessionmaker) as session:
            await slack_installs.save_installation(session, self._cipher, data)

    # --- Finding -------------------------------------------------------------

    async def async_find_bot(
        self,
        *,
        enterprise_id: str | None,
        team_id: str | None,
        is_enterprise_install: bool | None = False,
    ) -> Bot | None:
        """None means "not installed here".

        A TOKEN_ENCRYPTION_KEY that doesn't match the stored tokens raises
        instead, deliberately: it is a deployment mistake, and reporting it as
        "not installed" would send people to reinstall an app that is fine.
        """
        async with self._sessionmaker() as session:
            install = await slack_installs.find_install(
                session,
                self._cipher,
                team_id=team_id,
                enterprise_id=enterprise_id,
                is_enterprise_install=bool(is_enterprise_install),
            )
        if install is None:
            return None
        return Bot(
            app_id=install.app_id,
            enterprise_id=install.enterprise_id,
            enterprise_name=install.enterprise_name,
            team_id=install.team_id,
            team_name=install.team_name,
            bot_token=install.bot_token,
            # Slack always sends these at install time, so a stored install has
            # them; "" would make Bolt treat the install as usable when it isn't.
            bot_id=install.bot_id or "",
            bot_user_id=install.bot_user_id or "",
            bot_scopes=install.bot_scopes,
            is_enterprise_install=install.is_enterprise_install,
            installed_at=(install.installed_at.timestamp() if install.installed_at else 0.0),
        )

    async def async_find_installation(
        self,
        *,
        enterprise_id: str | None,
        team_id: str | None,
        user_id: str | None = None,
        is_enterprise_install: bool | None = False,
    ) -> Installation | None:
        """The install, plus this person's own token when they have one.

        Bolt puts the user token it finds here into `context.user_token`, which
        is how a check knows whether the person has connected their account.
        """
        async with self._sessionmaker() as session:
            install = await slack_installs.find_install(
                session,
                self._cipher,
                team_id=team_id,
                enterprise_id=enterprise_id,
                is_enterprise_install=bool(is_enterprise_install),
            )
            if install is None:
                return None
            user = (
                await slack_installs.find_user_token(
                    session,
                    self._cipher,
                    user_id=user_id,
                    team_id=team_id,
                    enterprise_id=enterprise_id,
                    is_enterprise_install=bool(is_enterprise_install),
                )
                if user_id
                else None
            )

        return Installation(
            app_id=install.app_id,
            enterprise_id=install.enterprise_id,
            enterprise_name=install.enterprise_name,
            team_id=install.team_id,
            team_name=install.team_name,
            bot_token=install.bot_token,
            bot_id=install.bot_id,
            bot_user_id=install.bot_user_id,
            bot_scopes=install.bot_scopes,
            user_id=user_id or install.installed_by or "",
            user_token=user.token if user else None,
            user_scopes=list(user.scopes) if user else [],
            is_enterprise_install=install.is_enterprise_install,
            installed_at=(install.installed_at.timestamp() if install.installed_at else 0.0),
        )

    # --- Deleting ------------------------------------------------------------

    async def async_delete_bot(self, *, enterprise_id: str | None, team_id: str | None) -> None:
        async with session_scope(self._sessionmaker) as session:
            await slack_installs.revoke_install(
                session, team_id=team_id, enterprise_id=enterprise_id
            )

    async def async_delete_installation(
        self,
        *,
        enterprise_id: str | None,
        team_id: str | None,
        user_id: str | None = None,
    ) -> None:
        if user_id is None:
            # Bolt means "every member's install here". The uninstall handler
            # wipes the workspace outright; this only drops the tokens.
            async with session_scope(self._sessionmaker) as session:
                await slack_installs.revoke_all_user_tokens(
                    session, team_id=team_id, enterprise_id=enterprise_id
                )
            return
        async with session_scope(self._sessionmaker) as session:
            await slack_installs.revoke_user_tokens(
                session, user_ids=[user_id], team_id=team_id, enterprise_id=enterprise_id
            )

    async def async_delete_all(self, *, enterprise_id: str | None, team_id: str | None) -> None:
        """Remindly was removed: delete everything stored for the workspace."""
        external_id = team_id or enterprise_id
        if not external_id:
            return
        async with session_scope(self._sessionmaker) as session:
            deleted = await remove_workspace(session, Platform.SLACK, external_id)
        log.info("slack.workspace_deleted", team_id=team_id, data_deleted=deleted)
