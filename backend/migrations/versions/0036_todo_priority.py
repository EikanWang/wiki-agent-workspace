"""to-do list: a priority for each to-do, and the claim that keeps a to-do's GitHub issue from being made twice

Revision ID: 0036_todo_priority
Revises: 0035_todos
"""
from alembic import op
import sqlalchemy as sa

revision = "0036_todo_priority"
down_revision = "0035_todos"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("todos") as b:
        b.add_column(sa.Column("priority", sa.String(8), nullable=False, server_default="normal"))
        b.add_column(sa.Column("issue_claim", sa.String(36), nullable=True))
        b.add_column(sa.Column("issue_claim_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("todos") as b:
        b.drop_column("issue_claim_at")
        b.drop_column("issue_claim")
        b.drop_column("priority")
