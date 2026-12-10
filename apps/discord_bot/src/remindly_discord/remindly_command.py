"""/remindly: check a message for missing context before posting it.

    /remindly message: <text>   check the text directly
    /remindly                   open a popup for long or multi-line messages

The reply is private (only the author sees it): the nudges with their sources,
and buttons to add suggested text, copy the final message, edit it, or post it
through Remindly (as the author's name and avatar, via a channel webhook).

Posting is off unless an admin gives Remindly the Manage Webhooks permission:
without it the Post button simply doesn't appear.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import discord
from discord import app_commands

from remindly_core import jobs
from remindly_core.check import (
    CheckRequest,
    CheckResult,
    EvidenceOut,
    NudgeOut,
    WorkspaceNotFound,
    record_feedback,
    run_check,
)
from remindly_core.ingest import MessageInfo
from remindly_core.models import FeedbackAction, NudgeKind, Platform
from remindly_core.observability import get_logger
from remindly_discord.ingest import parent_channel_id, store_infos

if TYPE_CHECKING:
    from remindly_discord.bot import RemindlyBot

log = get_logger(__name__)

MAX_DRAFT = 2000  # Discord's message length limit
VIEW_TIMEOUT = 15 * 60
WEBHOOK_NAME = "Remindly"

KIND_LABELS = {
    NudgeKind.CONFLICT: "Conflicts with",
    NudgeKind.MISSING_CONTEXT: "Missing context",
    NudgeKind.OPEN_QUESTION: "Open question",
    NudgeKind.PROMISE: "Promise",
    NudgeKind.CHECKLIST: "Usually included",
}
COLOR_NUDGED = discord.Colour(0xC6F432)  # brand lime
COLOR_COMPLETE = discord.Colour(0x5E8C00)  # deep lime

# --- Pure helpers (unit tested) -----------------------------------------------


@dataclass
class DraftState:
    draft: str
    result: CheckResult
    added: set[int] = field(default_factory=set)  # nudge indexes whose text was added
    not_useful: set[int] = field(default_factory=set)
    posted: bool = False
    # Suggested text with its <placeholders> filled in by the user, by nudge index.
    filled: dict[int, str] = field(default_factory=dict)

    @property
    def insertable(self) -> list[int]:
        return [i for i, n in enumerate(self.result.nudges) if n.insert_text]

    def insert_for(self, index: int) -> str:
        return self.filled.get(index, self.result.nudges[index].insert_text)

    def needs_filling(self, index: int) -> list[str]:
        return [] if index in self.filled else placeholders(self.result.nudges[index].insert_text)

    def final_text(self) -> str:
        return final_text(self.draft, self.result.nudges, self.added, self.filled)


_PLACEHOLDER = re.compile(r"<([^<>\n]{1,45})>")
MAX_MODAL_FIELDS = 5  # Discord's limit


def placeholders(text: str) -> list[str]:
    """The blanks in a suggestion, e.g. "Environment: <staging/production>"."""
    return list(dict.fromkeys(_PLACEHOLDER.findall(text)))


def fill(text: str, values: dict[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def final_text(
    draft: str, nudges: list[NudgeOut], added: set[int], filled: dict[int, str] | None = None
) -> str:
    """The draft plus the suggested text of each added nudge, one per line."""
    filled = filled or {}
    extra = [filled.get(i, nudges[i].insert_text) for i in sorted(added) if nudges[i].insert_text]
    return "\n".join([draft.rstrip(), *extra])


def source_line(e: EvidenceOut) -> str:
    if e.kind == "checklist":
        return "Remindly checklist"
    parts = [p for p in (e.author, f"#{e.channel}" if e.channel else None) if p]
    when = f", {e.sent_at.day} {e.sent_at:%b}" if e.sent_at else ""
    line = " in ".join(parts) + when if parts else "Team memory"
    return f"{line} · [jump to message]({e.permalink})" if e.permalink else line


def _quote(text: str, limit: int = 1500) -> str:
    text = text if len(text) <= limit else text[: limit - 1] + "…"
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def render(state: DraftState, *, can_post: bool = True) -> discord.Embed:
    result = state.result
    text = state.final_text()
    if result.status == "nudged":
        count = len(result.nudges)
        title = f"Remindly found {count} thing{'s' if count > 1 else ''} to check"
        colour = COLOR_NUDGED
    elif result.status == "skipped":
        title = "Looks like a quick message: nothing to check"
        colour = COLOR_COMPLETE
    else:
        title = "Looks complete"
        colour = COLOR_COMPLETE
    if state.posted:
        title = "Posted ✓"
    embed = discord.Embed(title=title, description=_quote(text), colour=colour)
    for i, nudge in enumerate(result.nudges):
        status = ""
        if i in state.added:
            status = " · added"
        elif i in state.not_useful:
            status = " · marked not useful"
        sources = "\n".join(f"Source: {source_line(e)}" for e in nudge.evidence[:2])
        embed.add_field(
            name=f"{i + 1}. {KIND_LABELS.get(nudge.kind, 'Check')}{status}",
            value=f"{nudge.text}\n{sources}"[:1024],
            inline=False,
        )
    if len(text) > MAX_DRAFT:
        embed.set_footer(text=f"Too long to post: {len(text)}/{MAX_DRAFT} characters.")
    elif not state.posted and not can_post:
        embed.set_footer(
            text="Tip: give Remindly the Manage Webhooks permission and you can post "
            "in one click instead of copying."
        )
    elif result.status == "nudged" and not state.posted:
        embed.set_footer(text="Only you can see this. Nothing is posted until you press Post.")
    return embed


def _code_block(text: str) -> str:
    # A zero-width space stops the user's own ``` from closing the block early.
    return "```\n" + text.replace("```", "`​``") + "\n```"


class CannotPost(Exception):
    """This channel can't take a webhook post (e.g. not a text channel or thread)."""


# --- Discord UI ---------------------------------------------------------------


class DraftModal(discord.ui.Modal, title="Check a message with Remindly"):
    def __init__(
        self, bot: RemindlyBot, *, default: str = "", attachment: discord.Attachment | None = None
    ) -> None:
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot = bot
        self.attachment = attachment
        self.text: discord.ui.TextInput[DraftModal] = discord.ui.TextInput(
            label="Your message",
            style=discord.TextStyle.paragraph,
            placeholder="What you're about to post",
            default=default[:MAX_DRAFT] or None,
            max_length=MAX_DRAFT,
        )
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await check_and_reply(self.bot, interaction, self.text.value, self.attachment)


class FillModal(discord.ui.Modal, title="Fill in the details"):
    """Asks only for the blanks in the suggestions being added."""

    def __init__(self, view: NudgeView, indexes: list[int]) -> None:
        super().__init__(timeout=VIEW_TIMEOUT)
        self.nudge_view = view
        self.indexes = indexes
        names: list[str] = []
        for i in indexes:
            names += [n for n in view.state.needs_filling(i) if n not in names]
        self.fields: dict[str, discord.ui.TextInput[FillModal]] = {}
        for name in names[:MAX_MODAL_FIELDS]:
            field_input: discord.ui.TextInput[FillModal] = discord.ui.TextInput(
                label=name[:45], placeholder=name[:100], max_length=200
            )
            self.fields[name] = field_input
            self.add_item(field_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        values = {name: f.value.strip() for name, f in self.fields.items()}
        state = self.nudge_view.state
        for i in self.indexes:
            state.filled[i] = fill(state.result.nudges[i].insert_text, values)
        await self.nudge_view.add(interaction, self.indexes)


class _Button(discord.ui.Button["NudgeView"]):
    def __init__(self, action: str, index: int | None = None, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.action = action
        self.index = index

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.handle(interaction, self.action, self.index)


class NudgeView(discord.ui.View):
    def __init__(
        self,
        bot: RemindlyBot,
        state: DraftState,
        *,
        attachment: discord.Attachment | None,
        can_post: bool,
    ) -> None:
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot = bot
        self.state = state
        self.attachment = attachment
        self.can_post = can_post
        self.build()

    def build(self) -> None:
        self.clear_items()
        state = self.state
        if state.posted:
            return
        for i in state.insertable:
            added = i in state.added
            self.add_item(
                _Button(
                    "add",
                    i,
                    label=f"{'Added' if added else 'Add'} {i + 1}",
                    style=discord.ButtonStyle.success if added else discord.ButtonStyle.secondary,
                    row=0,
                )
            )
        for i in range(len(state.result.nudges)):
            self.add_item(
                _Button(
                    "not_useful",
                    i,
                    label=f"Not useful {i + 1}",
                    emoji="👎",
                    style=discord.ButtonStyle.secondary,
                    disabled=i in state.not_useful,
                    row=1,
                )
            )
        if self.can_post:
            self.add_item(
                _Button(
                    "post",
                    label="Post",
                    style=discord.ButtonStyle.primary,
                    disabled=len(state.final_text()) > MAX_DRAFT,
                    row=2,
                )
            )
        if len(state.insertable) > 1:
            self.add_item(_Button("add_all", label="Add all", row=2))
        self.add_item(_Button("edit", label="Edit", row=2))
        if not self.can_post:
            self.add_item(_Button("copy", label="Copy", row=2))

    async def _feedback(self, index: int, action: FeedbackAction) -> None:
        try:
            await record_feedback(self.bot.sessionmaker, self.state.result.nudges[index].id, action)
        except Exception:
            log.exception("discord.feedback_failed")

    async def _redraw(self, interaction: discord.Interaction) -> None:
        self.build()
        await interaction.response.edit_message(
            embed=render(self.state, can_post=self.can_post), view=self
        )

    async def handle(
        self, interaction: discord.Interaction, action: str, index: int | None
    ) -> None:
        state = self.state
        if action == "add" and index is not None:
            if index in state.added:
                state.added.discard(index)
                await self._redraw(interaction)
            else:
                await self._add_or_ask(interaction, [index])
        elif action == "add_all":
            await self._add_or_ask(
                interaction, [i for i in state.insertable if i not in state.added]
            )
        elif action == "not_useful" and index is not None:
            state.not_useful.add(index)
            state.added.discard(index)
            await self._feedback(index, FeedbackAction.NOT_USEFUL)
            await self._redraw(interaction)
        elif action == "copy":
            await interaction.response.send_message(
                "Copy your message:\n" + _code_block(state.final_text()), ephemeral=True
            )
        elif action == "edit":
            await interaction.response.send_modal(
                DraftModal(self.bot, default=state.final_text(), attachment=self.attachment)
            )
        elif action == "post":
            await self._post(interaction)

    async def _add_or_ask(self, interaction: discord.Interaction, indexes: list[int]) -> None:
        """Add suggestions; if any has blanks, ask for them first in a small popup."""
        if any(self.state.needs_filling(i) for i in indexes):
            await interaction.response.send_modal(FillModal(self, indexes))
        else:
            await self.add(interaction, indexes)

    async def add(self, interaction: discord.Interaction, indexes: list[int]) -> None:
        for i in indexes:
            if i not in self.state.added:
                self.state.added.add(i)
                await self._feedback(i, FeedbackAction.ADDED)
        await self._redraw(interaction)

    async def _post(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        text = self.state.final_text()
        try:
            await post_as_user(self.bot, interaction, text, self.attachment)
        except (discord.Forbidden, CannotPost):
            await interaction.followup.send(
                "Remindly can't post here: it needs the Manage Webhooks permission in this "
                "channel. Copy the message and post it yourself.",
                ephemeral=True,
            )
            return
        except Exception:
            log.exception("discord.post_failed")
            await interaction.followup.send(
                "Posting failed. Copy the message and post it yourself.", ephemeral=True
            )
            return
        self.state.posted = True
        self.build()
        self.stop()
        await interaction.edit_original_response(embed=render(self.state), view=None)


# --- Running a check and posting ----------------------------------------------


def _post_target(
    channel: object,
) -> tuple[discord.TextChannel | discord.ForumChannel | None, discord.Thread | None]:
    """The channel that owns the webhook, and the thread to post into (if any)."""
    if isinstance(channel, discord.Thread):
        parent = channel.parent
        if isinstance(parent, discord.TextChannel | discord.ForumChannel):
            return parent, channel
        return None, None
    if isinstance(channel, discord.TextChannel):
        return channel, None
    return None, None


def can_post_in(channel: object, me: discord.Member) -> bool:
    owner, _ = _post_target(channel)
    if owner is None:
        return False
    perms = owner.permissions_for(me)
    return perms.manage_webhooks and perms.send_messages


async def _webhook(
    bot: RemindlyBot, owner: discord.TextChannel | discord.ForumChannel
) -> discord.Webhook:
    cached = bot.webhooks.get(owner.id)
    if cached is not None:
        return cached
    for hook in await owner.webhooks():
        if hook.name == WEBHOOK_NAME and hook.user and bot.user and hook.user.id == bot.user.id:
            bot.webhooks[owner.id] = hook
            return hook
    hook = await owner.create_webhook(name=WEBHOOK_NAME, reason="Post via Remindly")
    bot.webhooks[owner.id] = hook
    return hook


async def post_as_user(
    bot: RemindlyBot,
    interaction: discord.Interaction,
    text: str,
    attachment: discord.Attachment | None,
) -> None:
    owner, thread = _post_target(interaction.channel)
    guild = interaction.guild
    user = interaction.user
    if owner is None or guild is None:
        raise CannotPost
    hook = await _webhook(bot, owner)
    files = [await attachment.to_file()] if attachment else []
    message = await hook.send(
        content=text,
        username=user.display_name,
        avatar_url=user.display_avatar.url,
        files=files,
        allowed_mentions=discord.AllowedMentions(
            everyone=interaction.permissions.mention_everyone, roles=False, users=True
        ),
        thread=thread if thread is not None else discord.utils.MISSING,
        wait=True,
    )
    log.info("discord.posted_via_remindly", guild_id=str(guild.id))
    # Webhook messages look like bot messages, so ingest skips them: store this
    # one under the real author so it becomes part of the team's memory.
    channel_id, stored = await store_infos(
        bot,
        guild.id,
        str(owner.id),
        [
            MessageInfo(
                external_id=str(message.id),
                channel_external_id=str(owner.id),
                author_external_id=str(user.id),
                author_name=user.display_name,
                content=text,
                sent_at=message.created_at,
                platform_thread_id=str(thread.id) if thread else None,
            )
        ],
    )
    if channel_id is not None and stored:
        await jobs.enqueue_process_channel(bot.queue, channel_id)


async def check_and_reply(
    bot: RemindlyBot,
    interaction: discord.Interaction,
    draft: str,
    attachment: discord.Attachment | None,
) -> None:
    """Run the check and send the private reply. The interaction must be deferred."""
    guild = interaction.guild
    channel = interaction.channel
    if guild is None:
        return
    parent_id = parent_channel_id(channel)
    parent = guild.get_channel(parent_id) if parent_id else None
    request = CheckRequest(
        platform=Platform.DISCORD,
        workspace_external_id=str(guild.id),
        channel_external_id=str(parent_id) if parent_id else None,
        channel_name=getattr(parent, "name", None),
        user_external_id=str(interaction.user.id),
        draft=draft,
        has_attachments=attachment is not None,
    )
    try:
        result = await run_check(bot.sessionmaker, bot.settings, request, redis=bot.queue)
    except WorkspaceNotFound:
        await interaction.followup.send(
            "Remindly isn't set up in this server yet. An admin can run /remindly-setup.",
            ephemeral=True,
        )
        return
    except Exception:
        log.exception("discord.check_failed")
        await interaction.followup.send(
            "Remindly couldn't check this right now. Try again in a moment.", ephemeral=True
        )
        return

    state = DraftState(draft=draft, result=result)
    can_post = can_post_in(channel, guild.me)
    view = NudgeView(bot, state, attachment=attachment, can_post=can_post)
    await interaction.followup.send(
        embed=render(state, can_post=can_post), view=view, ephemeral=True
    )


def register(bot: RemindlyBot) -> None:
    @bot.tree.command(
        name="remindly", description="Check your message for missing context before you post it"
    )
    @app_commands.guild_only()
    @app_commands.describe(
        message="What you're about to post. Leave it empty for a bigger box.",
        file="A file you'll post with the message",
    )
    async def remindly(
        interaction: discord.Interaction,
        message: app_commands.Range[str, 1, MAX_DRAFT] | None = None,
        file: discord.Attachment | None = None,
    ) -> None:
        if message is None:
            await interaction.response.send_modal(DraftModal(bot, attachment=file))
            return
        # Checks can take a few seconds; Discord needs an answer within 3.
        await interaction.response.defer(ephemeral=True, thinking=True)
        await check_and_reply(bot, interaction, message, file)
