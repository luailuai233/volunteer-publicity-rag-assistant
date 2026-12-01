"""Persist publicity confirmations and demo mutations in the main database.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pending_actions",
        sa.Column("action_id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("session_id", sa.String(64), nullable=False),
        sa.Column("action", sa.JSON(), nullable=False),
        sa.Column("expires_at_unix", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pending_actions_user_id", "pending_actions", ["user_id"])
    op.create_index("ix_pending_actions_session_id", "pending_actions", ["session_id"])
    op.create_index("ix_pending_actions_expires_at_unix", "pending_actions", ["expires_at_unix"])
    op.create_table(
        "promo_review_tasks",
        sa.Column("review_id", sa.String(64), primary_key=True),
        sa.Column("draft_id", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_promo_review_tasks_draft_id", "promo_review_tasks", ["draft_id"])
    op.create_index("ix_promo_review_tasks_status", "promo_review_tasks", ["status"])
    op.create_table(
        "promo_review_comments",
        sa.Column("comment_id", sa.String(64), primary_key=True),
        sa.Column("review_id", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_promo_review_comments_review_id", "promo_review_comments", ["review_id"])


def downgrade() -> None:
    op.drop_index("ix_promo_review_comments_review_id", table_name="promo_review_comments")
    op.drop_table("promo_review_comments")
    op.drop_index("ix_promo_review_tasks_status", table_name="promo_review_tasks")
    op.drop_index("ix_promo_review_tasks_draft_id", table_name="promo_review_tasks")
    op.drop_table("promo_review_tasks")
    op.drop_index("ix_pending_actions_expires_at_unix", table_name="pending_actions")
    op.drop_index("ix_pending_actions_session_id", table_name="pending_actions")
    op.drop_index("ix_pending_actions_user_id", table_name="pending_actions")
    op.drop_table("pending_actions")
