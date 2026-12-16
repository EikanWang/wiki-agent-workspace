"""to-do list: what was last sent to GitHub to make a to-do's issue, while it is not known whether GitHub made it

Revision ID: 0037_todo_issue_attempt
Revises: 0036_todo_priority
"""
from alembic import op
import sqlalchemy as sa

revision = "0037_todo_issue_attempt"
down_revision = "0036_todo_priority"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("todos") as b:
        b.add_column(sa.Column("issue_attempt", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("todos") as b:
        b.drop_column("issue_attempt")
