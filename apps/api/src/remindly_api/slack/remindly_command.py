"""`/remindly` on Slack: the modal, the Add buttons and Send-as-you.

The shape of the conversation, and why:

    /remindly [message]   ack, then open a modal straight away — a trigger_id
                          only lives a few seconds and a check takes longer
      no message  ->      a box to write in, then "Check"
      a message   ->      "Checking…", replaced by the result

    the result    ->      your message, editable in place; each nudge with
                          "Add" and "Not useful"; "Check again"; and Send,
                          which posts it as you

Nothing is held on the server between clicks. Slack hands the whole view back
every time, so the message box carries the draft and each button carries its own
suggestion (see `views`). That is not just convenient: a Slack check's nudges
are deliberately not stored, so there would be nothing to look up.

Posting is the one place Slack is kinder than Discord. Discord needs a channel
webhook to post under someone's name; here the person's own token does it, and
they granted `chat:write` when they connected.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from redis.asyncio import Redis
from slack_bolt.async_app import AsyncApp
from slack_bolt.context.ack.async_ack import AsyncAck
from slack_bolt.context.async_context import AsyncBoltContext
from slack_bolt.context.respond.async_respond import AsyncRespond
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from remindly_api.slack import views
from remindly_api.slack.search import source_for
from remindly_core import slack_installs
from remindly_core.check import (
    CheckRequest,
    CheckResult,
    EvidenceSourceError,
    WorkspaceNotFound,
    record_feedback,
    run_check,
)
from remindly_core.check.engine import MAX_DRAFT_CHARS
from remindly_core.config import Settings
from remindly_core.crypto import TokenCipher
from remindly_core.models import FeedbackAction, Platform
from remindly_core.observability import get_logger
from remindly_core.slack_links import install_url

log = get_logger(__name__)

SEND_TIMEOUT_SECONDS = 10


def connect_prompt(settings: Settings) -> str:
    return (
        "*Connect your Slack account to use Remindly.*\n"
        "A check reads Slack as you, so it only ever sees what you can see, and "
        f"nothing from Slack is stored.\n<{install_url(settings.public_api_url)}|Connect Remindly>"
    )


def reconnect_prompt(settings: Settings, missing: tuple[str, ...]) -> str:
    return (
        "*Remindly needs one more permission from you.*\n"
        f"Reconnect to grant: {', '.join(missing)}.\n"
        f"<{install_url(settings.public_api_url)}|Reconnect Remindly>"
    )


def blanks_error(blanks: list[str]) -> str:
    """Slack would turn a leftover `<placeholder>` into a broken link, so Send
    refuses until the blanks are filled."""
    joined = ", ".join(blanks[:3])
    return f"Fill in the blanks first: {joined}"


class RemindlyCommand:
    """The command's handlers, and what they need.

    Each listener below is a plain method: `register` only binds them to Bolt.
    That keeps them callable in tests with a fake Slack client, the way the
    Discord side can call `NudgeView.handle` directly.
    """

    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        redis: Redis,
        cipher: TokenCipher,
    ) -> None:
        self.settings = settings
        self.sessionmaker = sessionmaker
        self.redis = redis
        self.cipher = cipher

    async def user_token(
        self, context: AsyncBoltContext
    ) -> tuple[slack_installs.SlackUserToken | None, str | None]:
        """This member's token, or the message explaining what to do instead."""
        if not context.user_id:
            return None, connect_prompt(self.settings)
        async with self.sessionmaker() as session:
            token = await slack_installs.find_user_token(
                session,
                self.cipher,
                user_id=context.user_id,
                team_id=context.team_id,
                enterprise_id=context.enterprise_id,
                is_enterprise_install=bool(context.is_enterprise_install),
            )
        if token is None:
            return None, connect_prompt(self.settings)
        if token.missing_scopes:
            return None, reconnect_prompt(self.settings, token.missing_scopes)
        return token, None

    def workspace(self, context: AsyncBoltContext) -> str | None:
        try:
            return slack_installs.workspace_external_id(
                team_id=context.team_id,
                enterprise_id=context.enterprise_id,
                is_enterprise_install=bool(context.is_enterprise_install),
            )
        except slack_installs.SlackInstallError:
            log.warning("slack.request_without_workspace")
            return None

    async def check(
        self,
        context: AsyncBoltContext,
        token: slack_installs.SlackUserToken,
        *,
        draft: str,
        channel_id: str | None,
        channel_name: str | None,
    ) -> CheckResult | str:
        """The check, or the message to show instead of one."""
        workspace = self.workspace(context)
        if workspace is None or not context.user_id:
            return connect_prompt(self.settings)
        request = CheckRequest(
            platform=Platform.SLACK,
            workspace_external_id=workspace,
            channel_external_id=channel_id,
            channel_name=channel_name,
            user_external_id=context.user_id,
            draft=draft[:MAX_DRAFT_CHARS],
        )
        source = source_for(
            self.settings,
            self.redis,
            token=token.token,
            who=f"{workspace}:{context.user_id}",
        )
        try:
            return await run_check(
                self.sessionmaker, self.settings, request, source=source, redis=self.redis
            )
        except EvidenceSourceError as exc:
            # The search can't run as them. Say what to do; never imply the
            # draft is fine when nothing was actually checked.
            log.info("slack.check_unavailable", reason=exc.reason, user_id=context.user_id)
            return exc.hint
        except WorkspaceNotFound:
            return connect_prompt(self.settings)

    async def feedback(self, value: str, action: FeedbackAction) -> None:
        """Record what they did with a nudge. Never worth failing a click over."""
        try:
            nudge_id = str(json.loads(value or "{}").get("nudge"))
        except json.JSONDecodeError:
            return
        await self.record(nudge_id, action)

    async def record(self, nudge_id: str, action: FeedbackAction) -> None:
        try:
            parsed = uuid.UUID(nudge_id)
        except (ValueError, TypeError, AttributeError):
            return
        try:
            await record_feedback(self.sessionmaker, parsed, action)
        except Exception:
            log.exception("slack.feedback_failed")

    async def passed_over(self, view: dict[str, Any]) -> None:
        """Nudges still unanswered when they pressed Send.

        They read it and sent anyway, which is a weaker signal than pressing a
        button would have been: recorded as DISMISSED, which deliberately does
        not count towards going quiet about a whole kind of nudge.
        """
        for nudge_id in views.shown_nudges(view):
            await self.record(nudge_id, FeedbackAction.DISMISSED)

    # --- The handlers -------------------------------------------------------

    async def on_command(
        self,
        command: dict[str, Any],
        client: AsyncWebClient,
        context: AsyncBoltContext,
        respond: AsyncRespond,
    ) -> None:
        """`/remindly [message]`. Already acked by the caller."""
        draft = str(command.get("text") or "").strip()
        channel_id = str(command.get("channel_id") or "") or None
        channel_name = str(command.get("channel_name") or "") or None
        trigger_id = str(command.get("trigger_id") or "")

        if not trigger_id:  # no modal possible; say something rather than nothing
            await respond(text=connect_prompt(self.settings), response_type="ephemeral")
            return

        # Open before anything slow: a trigger_id expires in seconds, and a
        # check takes longer than that.
        opened = await client.views_open(
            trigger_id=trigger_id,
            view=views.loading_view(draft) if draft else views.draft_view(channel_id, channel_name),
        )
        view_id = str(((opened.get("view") or {}).get("id")) or "")

        token, problem = await self.user_token(context)
        if token is None:
            await client.views_update(view_id=view_id, view=views.notice_view(problem or ""))
            log.info("slack.command_blocked", user_id=context.user_id)
            return
        if not draft:
            return  # they write it in the box and press Check

        outcome = await self.check(
            context, token, draft=draft, channel_id=channel_id, channel_name=channel_name
        )
        await client.views_update(
            view_id=view_id, view=_result_or_notice(outcome, draft, channel_id, channel_name)
        )

    async def on_check(
        self, body: dict[str, Any], client: AsyncWebClient, context: AsyncBoltContext
    ) -> None:
        """ "Check" on the writing box. The caller has already acked with the
        loading view, so this only has to fill it in."""
        view = body.get("view") or {}
        draft = views.draft_from_view(view)
        channel_id, channel_name = views.read_metadata(view)
        view_id = str(view.get("id") or "")

        token, problem = await self.user_token(context)
        if token is None:
            await client.views_update(view_id=view_id, view=views.notice_view(problem or ""))
            return
        outcome = await self.check(
            context, token, draft=draft, channel_id=channel_id, channel_name=channel_name
        )
        await client.views_update(
            view_id=view_id, view=_result_or_notice(outcome, draft, channel_id, channel_name)
        )

    async def on_send(self, ack: AsyncAck, body: dict[str, Any], context: AsyncBoltContext) -> None:
        """Send: post the message as the person, with their own token."""
        view = body.get("view") or {}
        draft = views.draft_from_view(view)
        channel_id, _ = views.read_metadata(view)
        block_id = views.draft_block_id(view)

        blanks = views.placeholders(draft)
        if blanks:
            await ack(response_action="errors", errors={block_id: blanks_error(blanks)})
            return
        if not draft:
            await ack(response_action="errors", errors={block_id: "There's nothing to send."})
            return
        if not channel_id:
            await ack(
                response_action="errors",
                errors={block_id: "Remindly can't tell which channel this is for."},
            )
            return

        token, problem = await self.user_token(context)
        if token is None:
            await ack(response_action="update", view=views.notice_view(problem or ""))
            return

        try:
            await self.post_as_user(token.token, channel_id, draft)
        except SlackApiError as exc:
            code = str((exc.response or {}).get("error") or "unknown")
            log.warning("slack.send_failed", code=code, user_id=context.user_id)
            await ack(response_action="errors", errors={block_id: send_error(code)})
            return
        except Exception:
            log.exception("slack.send_failed")
            await ack(response_action="errors", errors={block_id: send_error("unknown")})
            return

        log.info("slack.sent_via_remindly", user_id=context.user_id)
        await ack()  # closes the modal; the message is in the channel now
        await self.passed_over(view)

    async def post_as_user(self, token: str, channel_id: str, text: str) -> None:
        """Posted by them, not by Remindly: their own token, their own name."""
        client = AsyncWebClient(token=token, timeout=SEND_TIMEOUT_SECONDS)
        await client.chat_postMessage(channel=channel_id, text=text)

    async def on_add(
        self, action: dict[str, Any], body: dict[str, Any], client: AsyncWebClient
    ) -> None:
        """Add a suggestion to the message, keeping anything already typed."""
        view = body.get("view") or {}
        try:
            suggestion = str(json.loads(action.get("value") or "{}").get("insert") or "")
        except json.JSONDecodeError:
            suggestion = ""
        draft = views.append_suggestion(views.draft_from_view(view), suggestion)
        updated = views.mark_button(
            views.with_draft(view, draft), str(action.get("action_id")), "Added", style="primary"
        )
        try:
            nudge_id = str(json.loads(action.get("value") or "{}").get("nudge"))
        except json.JSONDecodeError:
            nudge_id = ""
        await _update(client, view, views.mark_added(updated, nudge_id))
        await self.feedback(str(action.get("value") or ""), FeedbackAction.ADDED)

    async def on_recheck(
        self,
        action: dict[str, Any],
        body: dict[str, Any],
        client: AsyncWebClient,
        context: AsyncBoltContext,
    ) -> None:
        """Check again after an edit. It costs another Slack search, which is
        why it's a button and not something that happens as you type."""
        view = body.get("view") or {}
        draft = views.draft_from_view(view)
        channel_id, channel_name = views.read_metadata(view)
        # Say something straight away: the check takes a couple of seconds.
        await _update(
            client,
            view,
            views.mark_button(views.keep_typing(view), str(action.get("action_id")), "Checking…"),
        )

        view_id = str(view.get("id") or "")
        token, problem = await self.user_token(context)
        if token is None:
            await client.views_update(view_id=view_id, view=views.notice_view(problem or ""))
            return
        outcome = await self.check(
            context, token, draft=draft, channel_id=channel_id, channel_name=channel_name
        )
        await client.views_update(
            view_id=view_id,
            view=_result_or_notice(
                outcome, draft, channel_id, channel_name, revision=views.next_revision(view) + 1
            ),
        )


def register(
    app: AsyncApp,
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: TokenCipher,
) -> RemindlyCommand:
    """Bind the handlers above to Bolt. Returns them, which tests find useful."""
    handlers = RemindlyCommand(settings, sessionmaker, redis, cipher)

    @app.command("/remindly")
    async def handle_command(
        ack: AsyncAck,
        respond: AsyncRespond,
        command: dict[str, Any],
        client: AsyncWebClient,
        context: AsyncBoltContext,
    ) -> None:
        await ack()  # Slack wants an answer within 3 seconds
        await handlers.on_command(command, client, context, respond)

    @app.view_submission(views.DRAFT_CALLBACK)
    async def handle_check(
        ack: AsyncAck,
        body: dict[str, Any],
        client: AsyncWebClient,
        context: AsyncBoltContext,
    ) -> None:
        view = body.get("view") or {}
        draft = views.draft_from_view(view)
        if not draft:
            await ack(
                response_action="errors",
                errors={views.draft_block_id(view): "Write the message you want to check."},
            )
            return
        # Swap to "Checking…" within the 3 seconds, then fill it in.
        await ack(response_action="update", view=views.loading_view(draft))
        await handlers.on_check(body, client, context)

    @app.view_submission(views.SEND_CALLBACK)
    async def handle_send(ack: AsyncAck, body: dict[str, Any], context: AsyncBoltContext) -> None:
        await handlers.on_send(ack, body, context)

    @app.action(re.compile(rf"^{views.ADD_ACTION}:\d+$"))
    async def handle_add(
        ack: AsyncAck, action: dict[str, Any], body: dict[str, Any], client: AsyncWebClient
    ) -> None:
        await ack()
        await handlers.on_add(action, body, client)

    @app.action(views.RECHECK_ACTION)
    async def handle_recheck(
        ack: AsyncAck,
        action: dict[str, Any],
        body: dict[str, Any],
        client: AsyncWebClient,
        context: AsyncBoltContext,
    ) -> None:
        await ack()
        await handlers.on_recheck(action, body, client, context)

    return handlers


def _result_or_notice(
    outcome: CheckResult | str,
    draft: str,
    channel_id: str | None,
    channel_name: str | None,
    *,
    revision: int = 0,
) -> dict[str, Any]:
    if isinstance(outcome, str):
        return views.notice_view(outcome)
    return views.result_view(
        draft,
        outcome,
        channel_id=channel_id,
        channel_name=channel_name,
        revision=revision,
    )


async def _update(client: AsyncWebClient, original: dict[str, Any], view: dict[str, Any]) -> None:
    """Replace the open modal. `hash` makes two fast clicks safe: Slack refuses
    the second rather than applying it to a view that has moved on."""
    try:
        await client.views_update(
            view_id=str(original.get("id") or ""),
            hash=str(original.get("hash") or "") or None,
            view=view,
        )
    except SlackApiError as exc:
        code = str((exc.response or {}).get("error") or "unknown")
        if code != "hash_conflict":
            raise
        log.info("slack.view_update_raced")


def send_error(code: str) -> str:
    if code in ("not_in_channel", "channel_not_found", "is_archived"):
        return "You're not in that channel any more, so Remindly can't post there as you."
    if code in ("msg_too_long",):
        return "That message is too long for Slack."
    if code in ("restricted_action", "no_permission", "ekm_access_denied"):
        return "Slack wouldn't let that message be posted in this channel."
    return "Sending failed. Copy your message and post it yourself."


__all__ = [
    "RemindlyCommand",
    "blanks_error",
    "connect_prompt",
    "reconnect_prompt",
    "register",
    "send_error",
]
