"""to-do list: new things of Repo Insights and AI Radar (or your own) to follow up, with a status, notes, a due date,
a GitHub assignee and the GitHub issue made for it

Revision ID: 0035_todos
Revises: 0034_workflow_composition
"""
from alembic import op
import sqlalchemy as sa

revision = "0035_todos"
down_revision = "0034_workflow_composition"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "todos",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="open"),
        sa.Column("source", sa.String(12), nullable=False, server_default="manual"),
        sa.Column("repo", sa.Text(), nullable=True),
        sa.Column("source_key", sa.Text(), nullable=True),
        sa.Column("source_label", sa.Text(), nullable=True),
        sa.Column("name_key", sa.Text(), nullable=True),
        sa.Column("context", sa.Text(), nullable=False, server_default=""),
        sa.Column("assignee", sa.String(100), nullable=True),
        sa.Column("due", sa.String(10), nullable=True),
        sa.Column("issue_url", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_todos_repo", "todos", ["repo"])


def downgrade() -> None:
    op.drop_index("ix_todos_repo", table_name="todos")
    op.drop_table("todos")
