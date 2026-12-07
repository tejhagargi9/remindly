"""Database tables (SQLAlchemy 2 declarative models).

Shape of the data:

    Workspace (a Discord server or Slack workspace)
     ├─ Install         who installed Remindly, encrypted bot token, scopes
     ├─ UserToken       Slack only: one member's encrypted user token
     ├─ Channel         admin allow-list: Remindly only reads allowed channels
     │   ├─ Message     Discord only (Slack is searched live and never stored)
     │   └─ Thread      a conversation grouped from messages
     ├─ Fact            something worth remembering (decision, promise, PR, …),
     │   └─ FactEmbedding   vector for retrieval (pgvector)
     └─ Check           one /remindly run (the draft itself is never stored)
         └─ Nudge       what Remindly suggested, with its evidence
             └─ Feedback    added / dismissed / not useful

Privacy rules the schema enforces:
- Deleting a message deletes the facts that came from it (ON DELETE CASCADE),
  so "deleted on Discord" means "deleted from memory".
- Deleting a workspace deletes everything under it (the dashboard "wipe all").
- Drafts are never stored: a check keeps only a keyed hash of the draft.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any, ClassVar

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Fixed so the vector column can have an index. Changing it needs a migration
# and re-embedding. Must match settings.embedding_dimensions.
EMBEDDING_DIMENSIONS = 1024

# Predictable constraint names, so Alembic migrations are stable.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map: ClassVar[dict[Any, Any]] = {dict[str, Any]: JSONB}


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Platform(enum.StrEnum):
    DISCORD = "discord"
    SLACK = "slack"


class InstallStatus(enum.StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class FactKind(enum.StrEnum):
    DECISION = "decision"
    REQUIREMENT = "requirement"
    PROMISE = "promise"
    QUESTION = "question"
    PULL_REQUEST = "pull_request"
    DEADLINE = "deadline"
    OTHER = "other"


class NudgeKind(enum.StrEnum):
    MISSING_CONTEXT = "missing_context"  # something the team said that the draft leaves out
    CONFLICT = "conflict"  # the draft contradicts something current
    OPEN_QUESTION = "open_question"  # someone asked about this and is waiting
    PROMISE = "promise"  # a commitment related to the draft
    CHECKLIST = "checklist"  # a field this kind of message usually needs


class FeedbackAction(enum.StrEnum):
    ADDED = "added"
    DISMISSED = "dismissed"
    NOT_USEFUL = "not_useful"
    USEFUL = "useful"


def _pg_enum(cls: type[enum.StrEnum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda e: [m.value for m in e])


class Workspace(Base):
    """A Discord server (guild) or Slack workspace (team)."""

    __tablename__ = "workspaces"
    __table_args__ = (UniqueConstraint("platform", "external_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    platform: Mapped[Platform] = mapped_column(_pg_enum(Platform, "platform"))
    external_id: Mapped[str] = mapped_column(String(64))  # guild id / team id
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    installs: Mapped[list[Install]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan", passive_deletes=True
    )
    user_tokens: Mapped[list[UserToken]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan", passive_deletes=True
    )
    channels: Mapped[list[Channel]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan", passive_deletes=True
    )


class Install(Base):
    """One installation of the app into a workspace, with its encrypted bot token.

    The `slack_*` / `app_id` / `enterprise_*` columns are only filled in for
    Slack: Discord's bot token is one static token for the whole app, not one
    per server, so it lives in DISCORD_BOT_TOKEN instead of here.
    """

    __tablename__ = "installs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[InstallStatus] = mapped_column(
        _pg_enum(InstallStatus, "install_status"), default=InstallStatus.ACTIVE
    )
    installed_by_external_user_id: Mapped[str | None] = mapped_column(String(64))
    # Encrypted with TOKEN_ENCRYPTION_KEY (remindly_core.crypto). Never stored in plain text.
    bot_token_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    installed_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Slack only. Bolt needs the bot's own ids back to authorize each request.
    app_id: Mapped[str | None] = mapped_column(String(64))
    bot_id: Mapped[str | None] = mapped_column(String(64))
    bot_user_id: Mapped[str | None] = mapped_column(String(64))
    # Set on Enterprise Grid. `is_enterprise_install` means the token covers the
    # whole org, and the workspace's external_id is the enterprise id.
    enterprise_id: Mapped[str | None] = mapped_column(String(64))
    enterprise_name: Mapped[str | None] = mapped_column(String(200))
    is_enterprise_install: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )

    workspace: Mapped[Workspace] = relationship(back_populates="installs")


class UserToken(Base):
    """One member's own OAuth token.

    Slack only, and the reason is the privacy model: nothing from Slack is
    stored, so a check searches Slack live *as the person running it*, with
    their token and therefore their visibility. On Discord, Remindly posts
    through a webhook and needs no per-person token.
    """

    __tablename__ = "user_tokens"
    __table_args__ = (UniqueConstraint("workspace_id", "external_user_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    external_user_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[InstallStatus] = mapped_column(
        _pg_enum(InstallStatus, "install_status"), default=InstallStatus.ACTIVE
    )
    # Encrypted with TOKEN_ENCRYPTION_KEY (remindly_core.crypto). Never stored in plain text.
    token_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    # What the person actually granted. Compared against the scopes Remindly
    # needs now, so a token granted before a new scope can be spotted.
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    workspace: Mapped[Workspace] = relationship(back_populates="user_tokens")


class Channel(Base):
    """A channel Remindly knows about. Only channels with `is_allowed` are read."""

    __tablename__ = "channels"
    __table_args__ = (UniqueConstraint("workspace_id", "external_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    external_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    # Admin allow-list. Off by default: nothing is read until an admin allows it.
    is_allowed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Backfill progress: the oldest message id fetched so far (Discord snowflake).
    backfill_cursor: Mapped[str | None] = mapped_column(String(64))
    backfill_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    workspace: Mapped[Workspace] = relationship(back_populates="channels")


class Thread(Base):
    """A conversation: messages grouped by reply chains, Discord threads and timing."""

    __tablename__ = "threads"

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    # Platform thread id when the platform has one (Discord thread channel).
    external_id: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Set when messages are added, edited or deleted; cleared once facts are extracted.
    needs_extraction: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    extracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class Message(Base):
    """A stored chat message. Discord only: Slack messages are never stored."""

    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("channel_id", "external_id"),
        Index("ix_messages_channel_sent_at", "channel_id", "sent_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"))
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("threads.id", ondelete="SET NULL"), index=True
    )
    external_id: Mapped[str] = mapped_column(String(64))
    # Set when the message is inside a platform thread (Discord thread or forum post).
    # channel_id is then the thread's parent channel, the one on the allow-list.
    platform_thread_id: Mapped[str | None] = mapped_column(String(64), index=True)
    reply_to_external_id: Mapped[str | None] = mapped_column(String(64))
    author_external_id: Mapped[str] = mapped_column(String(64))
    author_name: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class Fact(Base):
    """Something worth remembering, with the message it came from as proof."""

    __tablename__ = "facts"

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("threads.id", ondelete="SET NULL"), index=True
    )
    # The proof. Deleting the message deletes the fact.
    source_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[FactKind] = mapped_column(_pg_enum(FactKind, "fact_kind"))
    statement: Mapped[str] = mapped_column(Text)
    # Things the fact is about, e.g. {"prs": ["412"], "services": ["orders-db"], "people": [...]}
    entities: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    confidence: Mapped[float] = mapped_column(Float)
    # A newer fact that replaces this one (e.g. "launch moved to the 18th").
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("facts.id", ondelete="SET NULL")
    )
    prompt_version: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = _created_at()

    embedding: Mapped[FactEmbedding | None] = relationship(
        back_populates="fact", cascade="all, delete-orphan", passive_deletes=True
    )


class FactEmbedding(Base):
    """The vector for a fact. Separate table so facts can be re-embedded with a new model."""

    __tablename__ = "fact_embeddings"
    __table_args__ = (
        Index(
            "ix_fact_embeddings_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    fact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("facts.id", ondelete="CASCADE"), primary_key=True
    )
    # Denormalised so retrieval can filter by workspace without a join.
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    model: Mapped[str] = mapped_column(String(100))
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    created_at: Mapped[datetime] = _created_at()

    fact: Mapped[Fact] = relationship(back_populates="embedding")


class Check(Base):
    """One /remindly run. The draft is NOT stored: only a keyed hash of it."""

    __tablename__ = "checks"

    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_external_id: Mapped[str] = mapped_column(String(64))
    channel_external_id: Mapped[str | None] = mapped_column(String(64))
    draft_hash: Mapped[str] = mapped_column(String(64))
    # "skipped" (casual), "complete" (nothing missing) or "nudged".
    status: Mapped[str] = mapped_column(String(20))
    message_type: Mapped[str] = mapped_column(String(40))
    latency_ms: Mapped[int] = mapped_column()
    input_tokens: Mapped[int] = mapped_column(default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(default=0, server_default="0")
    cost_usd: Mapped[float | None] = mapped_column(Float)
    prompt_version: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = _created_at()

    nudges: Mapped[list[Nudge]] = relationship(
        back_populates="check", cascade="all, delete-orphan", passive_deletes=True
    )


class Nudge(Base):
    """A suggestion shown to the user, with the evidence (fact ids, permalinks)."""

    __tablename__ = "nudges"

    id: Mapped[uuid.UUID] = _uuid_pk()
    check_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("checks.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[NudgeKind] = mapped_column(_pg_enum(NudgeKind, "nudge_kind"))
    text: Mapped[str] = mapped_column(Text)
    insert_text: Mapped[str | None] = mapped_column(Text)
    # [{"fact_id": ..., "permalink": ...}] or [{"checklist": "pr_link"}]
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    confidence: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = _created_at()

    check: Mapped[Check] = relationship(back_populates="nudges")


class Feedback(Base):
    """What the user did with a nudge. Used to quiet kinds a user keeps dismissing."""

    __tablename__ = "feedback"
    __table_args__ = (UniqueConstraint("nudge_id", "action"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    nudge_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("nudges.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[FeedbackAction] = mapped_column(_pg_enum(FeedbackAction, "feedback_action"))
    created_at: Mapped[datetime] = _created_at()


__all__ = [
    "EMBEDDING_DIMENSIONS",
    "Base",
    "Channel",
    "Check",
    "Fact",
    "FactEmbedding",
    "FactKind",
    "Feedback",
    "FeedbackAction",
    "Install",
    "InstallStatus",
    "Message",
    "Nudge",
    "NudgeKind",
    "Platform",
    "Thread",
    "UserToken",
    "Workspace",
]
