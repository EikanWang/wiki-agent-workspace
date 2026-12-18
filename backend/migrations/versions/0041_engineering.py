"""Engineering: repositories whose GitHub backlog and own tasks Agent Force teams work through, and their items
(runs, pull requests, feedback, merge)

Revision ID: 0041_engineering
Revises: 0040_lesson_enforcement
"""
from alembic import op
import sqlalchemy as sa

revision = "0041_engineering"
down_revision = "0040_lesson_enforcement"
branch_labels = None
depends_on = None


def _text(name: str, default: str = "") -> sa.Column:
    return sa.Column(name, sa.Text(), nullable=False, server_default=default)


def upgrade() -> None:
    op.create_table(
        "engineering_repos",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("slug", sa.String(200), nullable=False, unique=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("base", sa.String(200), nullable=False, server_default="main"),
        _text("project_id"),
        _text("team_id"),
        _text("setup"),
        sa.Column("mode", sa.String(12), nullable=False, server_default="assisted"),
        sa.Column("paused", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("concurrency", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        _text("labels", "[]"),
        sa.Column("auto_sync", sa.Boolean(), nullable=False, server_default="0"),
        _text("error"),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "engineering_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("repo_id", sa.String(36), sa.ForeignKey("engineering_repos.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(8), nullable=False, server_default="github"),
        sa.Column("title", sa.Text(), nullable=False),
        _text("body"),
        sa.Column("number", sa.Integer(), nullable=True),
        _text("url"),
        _text("labels", "[]"),
        sa.Column("priority", sa.String(8), nullable=False, server_default="medium"),
        _text("depends_on", "[]"),
        _text("conflicts", "[]"),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(10), nullable=False, server_default="backlog"),
        sa.Column("held_from", sa.String(10), nullable=False, server_default=""),
        _text("detail"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("run_key", sa.String(80), nullable=False, server_default=""),
        _text("mission_id"),
        _text("missions", "[]"),
        sa.Column("commit", sa.String(64), nullable=False, server_default=""),
        _text("branch"),
        sa.Column("base_sha", sa.String(64), nullable=False, server_default=""),
        _text("evidence"),
        sa.Column("pr_number", sa.Integer(), nullable=True),
        _text("pr_url"),
        sa.Column("pr_state", sa.String(10), nullable=False, server_default=""),
        sa.Column("ci", sa.String(10), nullable=False, server_default=""),
        _text("feedback"),
        _text("feedback_done", "[]"),
        sa.Column("revised_head", sa.String(64), nullable=False, server_default=""),
        sa.Column("head_sha", sa.String(64), nullable=False, server_default=""),
        sa.Column("published_sha", sa.String(64), nullable=False, server_default=""),
        sa.Column("approved", sa.Boolean(), nullable=False, server_default="0"),
        _text("intent"),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("repo_id", "number", name="uq_engineering_items_repo_number"),
    )
    op.create_index("ix_engineering_items_repo_id", "engineering_items", ["repo_id"])


def downgrade() -> None:
    op.drop_index("ix_engineering_items_repo_id", table_name="engineering_items")
    op.drop_table("engineering_items")
    op.drop_table("engineering_repos")
