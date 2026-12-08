"""The Slack app: OAuth settings and the listeners.

`/remindly <message>` runs a real check: Slack is searched live with the
person's own token (`search.SlackLiveSource`) and the nudges come back as a
private message. The Block Kit modal, the Add buttons and Send-as-you are 2c;
until then the reply is plain text and the person copies their own message.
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
from remindly_api.slack.search import source_for
from remindly_api.slack.state_store import RedisOAuthStateStore
from remindly_core import slack_installs
from remindly_core.check import (
    CheckRequest,
    CheckResult,
    EvidenceSourceError,
    NudgeOut,
    WorkspaceNotFound,
    run_check,
)
from remindly_core.check.engine import MAX_DRAFT_CHARS
from remindly_core.config import Settings
from remindly_core.crypto import TokenCipher
from remindly_core.db import session_scope
from remindly_core.models import NudgeKind, Platform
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


USAGE = (
    "Type your message after the command and Remindly will check it:\n"
    "`/remindly Deploying the payments retry fix now`"
)

KIND_LABELS = {
    NudgeKind.CONFLICT: "Conflicts with",
    NudgeKind.MISSING_CONTEXT: "Missing context",
    NudgeKind.OPEN_QUESTION: "Open question",
    NudgeKind.PROMISE: "Promise",
    NudgeKind.CHECKLIST: "Usually included",
}
# Sources shown per nudge: enough to prove the point, not a wall of links.
MAX_SOURCES = 2


def _source_line(nudge: NudgeOut) -> list[str]:
    lines = []
    for e in nudge.evidence[:MAX_SOURCES]:
        if e.kind == "checklist":
            lines.append("    _Remindly checklist_")
            continue
        who = " in ".join(p for p in (e.author, f"#{e.channel}" if e.channel else None) if p)
        when = f", {e.sent_at.day} {e.sent_at:%b}" if e.sent_at else ""
        where = f"<{e.permalink}|jump to message>" if e.permalink else ""
        lines.append(f"    _{who}{when}_" + (f" · {where}" if where else ""))
    return lines


def render(result: CheckResult) -> str:
    """The check as a private Slack message. Plain text until the 2c modal."""
    if result.status == "skipped":
        return (
            "That's too short to check. Send it as it is — Remindly only looks "
            "at messages with something in them."
        )
    if not result.nudges:
        return (
            "*Nothing missing.* Remindly checked your draft against what your "
            "team has said and found nothing to add."
        )
    lines = ["*Before you send that:*"]
    for nudge in result.nudges:
        label = KIND_LABELS.get(nudge.kind, "Worth adding")
        lines.append(f"*{label}* — {nudge.text}")
        lines += _source_line(nudge)
        if nudge.insert_text:
            lines.append(f"    Suggested: `{nudge.insert_text}`")
    lines.append("_Nothing from Slack was stored. Edit your message and send it yourself._")
    return "\n".join(lines)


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

    _register_listeners(app, settings, sessionmaker, redis, cipher)
    return app


def _register_listeners(
    app: AsyncApp,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: TokenCipher,
) -> None:
    @app.command("/remindly")
    async def handle_remindly(
        ack: AsyncAck,
        respond: AsyncRespond,
        command: dict[str, Any],
        context: AsyncBoltContext,
    ) -> None:
        # Ack inside Slack's 3 seconds; the check answers through response_url.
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

        draft = str(command.get("text") or "").strip()
        if not draft:
            # 2c opens a modal here, for long or multi-line messages.
            await respond(text=USAGE, response_type="ephemeral")
            return

        workspace = _workspace_key(context)
        if workspace is None or user_id is None:
            await respond(text=_connect_prompt(settings), response_type="ephemeral")
            return

        request = CheckRequest(
            platform=Platform.SLACK,
            workspace_external_id=workspace,
            channel_external_id=context.channel_id,
            channel_name=str(command.get("channel_name") or "") or None,
            user_external_id=user_id,
            draft=draft[:MAX_DRAFT_CHARS],
        )
        source = source_for(settings, redis, token=token.token, who=f"{workspace}:{user_id}")
        try:
            result = await run_check(sessionmaker, settings, request, source=source, redis=redis)
        except EvidenceSourceError as exc:
            # The search can't run as them: say what to do, don't claim the
            # draft is fine.
            log.info("slack.check_unavailable", reason=exc.reason, user_id=user_id)
            await respond(text=exc.hint, response_type="ephemeral")
            return
        except WorkspaceNotFound:
            await respond(text=_connect_prompt(settings), response_type="ephemeral")
            return

        await respond(text=render(result), response_type="ephemeral")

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
