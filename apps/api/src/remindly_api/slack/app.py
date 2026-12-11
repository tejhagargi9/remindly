"""The Slack app: OAuth settings, and the listeners for its whole lifecycle.

This file owns installing, uninstalling and losing a token. `/remindly` itself —
the modal, the nudges, Add and Send — lives in `remindly_command`, the way the
Discord bot keeps its command apart from `bot.py`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis
from slack_bolt.async_app import AsyncApp
from slack_bolt.context.async_context import AsyncBoltContext
from slack_bolt.oauth.async_callback_options import (
    AsyncCallbackOptions,
    AsyncFailureArgs,
    AsyncSuccessArgs,
)
from slack_bolt.oauth.async_oauth_settings import AsyncOAuthSettings
from slack_bolt.response import BoltResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.dashboard.auth import _landing as dashboard_landing
from remindly_api.slack import remindly_command
from remindly_api.slack.installation_store import PostgresInstallationStore
from remindly_api.slack.state_store import RedisOAuthStateStore
from remindly_core import slack_installs
from remindly_core.config import Settings
from remindly_core.crypto import TokenCipher
from remindly_core.db import session_scope
from remindly_core.models import Platform
from remindly_core.observability import get_logger
from remindly_core.slack_links import BOT_SCOPES, USER_SCOPES
from remindly_core.workspaces import remove_workspace

log = get_logger(__name__)


async def _default_success(args: AsyncSuccessArgs) -> BoltResponse:
    """Bolt's own success handling, which sends people on to success_url."""
    return await args.default.success(args)


def _back_to_dashboard(url: str) -> Callable[[AsyncFailureArgs], Awaitable[BoltResponse]]:
    """A failed or cancelled install redirects to `url` instead of Bolt's page."""

    async def failure(args: AsyncFailureArgs) -> BoltResponse:
        log.info("slack.install_not_completed", reason=args.reason)
        return BoltResponse(
            status=302,
            headers={
                "Location": url,
                # As Bolt's own handler does: the one-time state cookie is spent.
                "Set-Cookie": args.settings.state_utils.build_set_cookie_for_deletion(),
            },
            body="",
        )

    return failure


INSTALL_PATH = "/slack/install"
REDIRECT_PATH = "/slack/oauth_redirect"
EVENTS_PATH = "/slack/events"


def build_slack_app(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: TokenCipher | None = None,
) -> AsyncApp:
    """Build the Bolt app. Caller must have checked `settings.slack_enabled`."""
    missing = settings.missing_slack_settings()
    if missing:
        raise RuntimeError(f"Slack isn't configured: {', '.join(missing)}")
    assert settings.slack_client_secret is not None  # narrowed by the check above
    assert settings.slack_signing_secret is not None

    cipher = cipher or TokenCipher.from_settings(settings)
    store = PostgresInstallationStore(sessionmaker, cipher)

    oauth_settings = AsyncOAuthSettings(
        client_id=settings.slack_client_id,
        client_secret=settings.slack_client_secret.get_secret_value(),
        scopes=list(BOT_SCOPES),
        user_scopes=list(USER_SCOPES),
        redirect_uri=f"{settings.public_api_url.rstrip('/')}{REDIRECT_PATH}",
        install_path=INSTALL_PATH,
        redirect_uri_path=REDIRECT_PATH,
        # Back to the website, which says what to do next. Without this people
        # land on Bolt's default "Installation successful!" page: a dead end
        # that doesn't mention the slash command they came here for.
        success_url=f"{settings.public_app_url.rstrip('/')}/connected?platform=slack",
        # Cancel on Slack's Allow page: back to the dashboard, which explains
        # and offers to install again, rather than Bolt's bare "Oops" page.
        # (Bolt takes a failure_url but its renderer never uses it.)
        callback_options=AsyncCallbackOptions(
            success=_default_success,
            failure=_back_to_dashboard(dashboard_landing(settings, error="install_cancelled")),
        ),
        # Straight to Slack's consent screen: the website's "Add to Slack"
        # button shouldn't land on a second button.
        install_page_rendering_enabled=False,
        installation_store=store,
        state_store=RedisOAuthStateStore(redis),
    )

    app = AsyncApp(
        signing_secret=settings.slack_signing_secret.get_secret_value(),
        oauth_settings=oauth_settings,
        installation_store=store,
        # Slack retries anything we don't answer in 3 seconds, so listeners ack
        # first and do their work after.
        process_before_response=False,
        raise_error_for_unhandled_request=False,
    )

    remindly_command.register(app, settings, sessionmaker, redis, cipher)
    _register_listeners(app, sessionmaker)
    return app


def _register_listeners(app: AsyncApp, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Install lifecycle only: `/remindly` registers itself in remindly_command."""

    @app.event("app_uninstalled")
    async def handle_uninstalled(context: AsyncBoltContext) -> None:
        """Remindly was removed: delete everything stored for the workspace."""
        external_id = _workspace_key(context)
        if external_id is None:
            return
        async with session_scope(sessionmaker) as session:
            deleted = await remove_workspace(session, Platform.SLACK, external_id)
        log.info("slack.uninstalled", workspace=external_id, data_deleted=deleted)

    @app.event("tokens_revoked")
    async def handle_tokens_revoked(event: dict[str, Any], context: AsyncBoltContext) -> None:
        """Someone (or an admin) took a token back. Forget it.

        `tokens.oauth` lists members whose own tokens were revoked;
        `tokens.bot` means the bot's token is gone, which leaves Remindly
        unable to work here at all.
        """
        tokens = event.get("tokens") or {}
        team_id = context.team_id
        enterprise_id = context.enterprise_id
        is_enterprise_install = bool(context.is_enterprise_install)
        user_ids = [str(u) for u in (tokens.get("oauth") or [])]
        bot_revoked = bool(tokens.get("bot"))

        async with session_scope(sessionmaker) as session:
            forgotten = await slack_installs.revoke_user_tokens(
                session,
                user_ids=user_ids,
                team_id=team_id,
                enterprise_id=enterprise_id,
                is_enterprise_install=is_enterprise_install,
            )
            if bot_revoked:
                await slack_installs.revoke_install(
                    session,
                    team_id=team_id,
                    enterprise_id=enterprise_id,
                    is_enterprise_install=is_enterprise_install,
                )
        log.info(
            "slack.tokens_revoked",
            team_id=team_id,
            user_tokens_forgotten=forgotten,
            bot_revoked=bot_revoked,
        )


def _workspace_key(context: AsyncBoltContext) -> str | None:
    """The external id the workspace is stored under, from a request's context."""
    try:
        return slack_installs.workspace_external_id(
            team_id=context.team_id,
            enterprise_id=context.enterprise_id,
            is_enterprise_install=bool(context.is_enterprise_install),
        )
    except slack_installs.SlackInstallError:
        log.warning("slack.event_without_workspace")
        return None
