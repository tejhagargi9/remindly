"""The Slack app: OAuth settings, and the listeners for its whole lifecycle.

This file owns installing, uninstalling and losing a token. `/remindly` itself —
the modal, the nudges, Add and Send — lives in `remindly_command`, the way the
Discord bot keeps its command apart from `bot.py`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from http.cookies import SimpleCookie
from typing import Any

from fastapi import Response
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
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.dashboard.auth import _landing as dashboard_landing
from remindly_api.dashboard.auth import set_session_cookie, sign_in_keeping_the_other
from remindly_api.slack import remindly_command
from remindly_api.slack.installation_store import PostgresInstallationStore
from remindly_api.slack.state_store import RedisOAuthStateStore
from remindly_core import slack_installs
from remindly_core.config import Settings
from remindly_core.crypto import TokenCipher
from remindly_core.db import session_scope
from remindly_core.models import Platform, Workspace
from remindly_core.observability import get_logger
from remindly_core.slack_links import BOT_SCOPES, USER_SCOPES
from remindly_core.workspaces import remove_workspace

log = get_logger(__name__)


def _signed_in_after_install(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
) -> Callable[[AsyncSuccessArgs], Awaitable[BoltResponse]]:
    """Bolt's own success page, plus a dashboard session for the installer.

    Slack's Allow step has already said who they are and which workspace they
    installed into, which is all "Sign in with Slack" would establish. Without
    this, someone who installs (or reinstalls after deleting everything) is
    sent through Slack's "Accept and Continue" screen straight afterwards.
    """

    async def success(args: AsyncSuccessArgs) -> BoltResponse:
        response = await args.default.success(args)
        try:
            cookie = await _installer_session_cookie(settings, sessionmaker, redis, args)
        except Exception:
            # The install worked; only the shortcut didn't. Signing in still does.
            log.exception("slack.install_sign_in_failed")
            return response
        if cookie:
            response.headers.setdefault("set-cookie", [])
            response.headers["set-cookie"] = [*response.headers["set-cookie"], cookie]
        return response

    return success


async def _installer_session_cookie(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    args: AsyncSuccessArgs,
) -> str | None:
    """The Set-Cookie value that signs the installer in, or None."""
    installation = args.installation
    team_id = installation.team_id or installation.enterprise_id
    if not team_id or not installation.user_id:
        return None
    async with sessionmaker() as db:
        workspace_id = (
            await db.execute(
                select(Workspace.id).where(
                    Workspace.platform == Platform.SLACK, Workspace.external_id == team_id
                )
            )
        ).scalar_one_or_none()
    if workspace_id is None:
        return None

    # Their display handle for the dashboard header. Slack's install response
    # carries only the user id; auth.test with their own token adds the name.
    name = installation.user_id
    token = installation.user_token or installation.bot_token
    if token:
        try:
            who = await AsyncWebClient(token=token, timeout=5).auth_test()
            name = str(who.get("user") or name)
        except SlackApiError:
            pass

    existing = SimpleCookie()
    for header in args.request.headers.get("cookie", []):
        existing.load(header)
    current = existing.get(settings.session_cookie_name)

    session_token = await sign_in_keeping_the_other(
        redis,
        sessionmaker,
        cookie=current.value if current else None,
        workspace_ids=[workspace_id],
        platform=Platform.SLACK,
        external_user_id=installation.user_id,
        name=name,
        ttl_seconds=settings.session_ttl_hours * 3600,
    )
    # Built by the same helper the sign-in route uses, so the attributes match.
    # Bolt's Starlette adapter re-sets every cookie as Secure, HttpOnly and
    # SameSite=Lax (keeping domain and max-age), which is production's own
    # setting; local development's SameSite=None is lost, so a local dashboard
    # on another site may still ask you to sign in once.
    carrier = Response()
    set_session_cookie(carrier, settings, session_token)
    log.info("dashboard.signed_in", workspace_id=str(workspace_id), via="slack_install")
    return carrier.headers["set-cookie"]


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
            success=_signed_in_after_install(settings, sessionmaker, redis),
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
