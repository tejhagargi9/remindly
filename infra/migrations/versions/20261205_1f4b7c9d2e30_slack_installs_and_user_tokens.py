"""slack: install details and per-member tokens

Revision ID: 1f4b7c9d2e30
Revises: 060027488251
Create Date: 2026-12-05 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "1f4b7c9d2e30"
down_revision: str | None = "060027488251"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Slack gives one bot token per workspace, with the bot's own ids; Discord
    # has one app-wide token, so these stay null there.
    op.add_column("installs", sa.Column("app_id", sa.String(length=64), nullable=True))
    op.add_column("installs", sa.Column("bot_id", sa.String(length=64), nullable=True))
    op.add_column("installs", sa.Column("bot_user_id", sa.String(length=64), nullable=True))
    op.add_column("installs", sa.Column("enterprise_id", sa.String(length=64), nullable=True))
    op.add_column("installs", sa.Column("enterprise_name", sa.String(length=200), nullable=True))
    op.add_column(
        "installs",
        sa.Column("is_enterprise_install", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "installs",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "user_tokens",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("external_user_id", sa.String(length=64), nullable=False),
        # Reuses the install_status type the initial migration created, so
        # create_type=False: it already exists.
        sa.Column(
            "status",
            postgresql.ENUM("active", "revoked", name="install_status", create_type=False),
            nullable=False,
        ),
        sa.Column("token_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("scopes", postgresql.ARRAY(sa.String(length=100)), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_user_tokens_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_tokens")),
        sa.UniqueConstraint(
            "workspace_id", "external_user_id", name=op.f("uq_user_tokens_workspace_id")
        ),
    )
    op.create_index(
        op.f("ix_user_tokens_workspace_id"), "user_tokens", ["workspace_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_user_tokens_workspace_id"), table_name="user_tokens")
    op.drop_table("user_tokens")
    op.drop_column("installs", "updated_at")
    op.drop_column("installs", "is_enterprise_install")
    op.drop_column("installs", "enterprise_name")
    op.drop_column("installs", "enterprise_id")
    op.drop_column("installs", "bot_user_id")
    op.drop_column("installs", "bot_id")
    op.drop_column("installs", "app_id")
