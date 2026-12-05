"""The Slack app: OAuth settings and the listeners Phase 2a needs.

Phase 2a is install and connect only. `/remindly` answers here so the command
never looks broken, but the modal, the nudges and the Send button are 2c.
"""

from __future__ import annotations

from typing import Any

from redis.asyncio import Redis
from slack_bolt.async_app import AsyncApp
from slack_bolt.context.ack.async_ack import AsyncAck
from slack_bolt.context.async_context import AsyncBoltContext
from slack_bolt.context.respond.async_respond import AsyncRespond
from slack_bolt.oauth.async_oauth_settings import AsyncOAuthSettings
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.slack.installation_store import PostgresInstallationStore
from remindly_api.slack.state_store import RedisOAuthStateStore
from remindly_core import slack_installs
from remindly_core.config import Settings
from remindly_core.crypto import TokenCipher
from remindly_core.db import session_scope
from remindly_core.models import Platform
from remindly_core.observability import get_logger
from remindly_core.slack_links import BOT_SCOPES, USER_SCOPES, install_url
from remindly_core.workspaces import remove_workspace

log = get_logger(__name__)

INSTALL_PATH = "/slack/install"
REDIRECT_PATH = "/slack/oauth_redirect"
EVENTS_PATH = "/slack/events"


def _connect_prompt(settings: Settings) -> str:
    return (
        "*Connect your Slack account to use Remindly.*\n"
        "A check reads Slack as you, so it only ever sees what you can see, and "
        f"nothing from Slack is stored.\n<{install_url(settings.public_api_url)}|Connect Remindly>"
    )


def _reconnect_prompt(settings: Settings, missing: tuple[str, ...]) -> str:
    return (
        "*Remindly needs one more permission from you.*\n"
        f"Reconnect to grant: {', '.join(missing)}.\n"
        f"<{install_url(settings.public_api_url)}|Reconnect Remindly>"
    )


def build_slack_app(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> AsyncApp:
    """Build the Bolt app. Caller must have checked `settings.slack_enabled`."""
    missing = settings.missing_slack_settings()
    if missing:
        raise RuntimeError(f"Slack isn't configured: {', '.join(missing)}")
    assert settings.slack_client_secret is not None  # narrowed by the check above
    assert settings.slack_signing_secret is not None

    cipher = TokenCipher.from_settings(settings)
    store = PostgresInstallationStore(sessionmaker, cipher)

    oauth_settings = AsyncOAuthSettings(
        client_id=settings.slack_client_id,
        client_secret=settings.slack_client_secret.get_secret_value(),
        scopes=list(BOT_SCOPES),
        user_scopes=list(USER_SCOPES),
        redirect_uri=f"{settings.public_api_url.rstrip('/')}{REDIRECT_PATH}",
        install_path=INSTALL_PATH,
        redirect_uri_path=REDIRECT_PATH,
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

    _register_listeners(app, settings, sessionmaker, cipher)
    return app


def _register_listeners(
    app: AsyncApp,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
) -> None:
    @app.command("/remindly")
    async def handle_remindly(
        ack: AsyncAck, respond: AsyncRespond, context: AsyncBoltContext
    ) -> None:
        await ack()
        team_id = context.team_id
        user_id = context.user_id
        enterprise_id = context.enterprise_id
        is_enterprise_install = bool(context.is_enterprise_install)

        async with sessionmaker() as session:
            token = (
                await slack_installs.find_user_token(
                    session,
                    cipher,
                    user_id=user_id,
                    team_id=team_id,
                    enterprise_id=enterprise_id,
                    is_enterprise_install=is_enterprise_install,
                )
                if user_id
                else None
            )

        if token is None:
            await respond(text=_connect_prompt(settings), response_type="ephemeral")
            log.info("slack.command_unconnected", team_id=team_id, user_id=user_id)
            return
        if token.missing_scopes:
            await respond(
                text=_reconnect_prompt(settings, token.missing_scopes),
                response_type="ephemeral",
            )
            log.info(
                "slack.command_missing_scopes",
                team_id=team_id,
                user_id=user_id,
                missing=list(token.missing_scopes),
            )
            return

        # Phase 2c replaces this with the modal, the nudges and the Send button.
        await respond(
            text=(
                "Your account is connected. Checking drafts arrives in the next "
                "release — nothing to do here yet."
            ),
            response_type="ephemeral",
        )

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
