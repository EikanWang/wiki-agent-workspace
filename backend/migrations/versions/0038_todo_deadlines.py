"""Give previously undated to-dos a week from upgrade and require deadlines."""
import datetime as dt

from alembic import op
import sqlalchemy as sa

revision = "0038_todo_deadlines"
down_revision = "0037_todo_issue_attempt"
branch_labels = None
depends_on = None


def upgrade() -> None:
    due = (dt.date.today() + dt.timedelta(days=7)).isoformat()
    op.execute(sa.text("UPDATE todos SET due = :due WHERE due IS NULL OR due = ''").bindparams(due=due))
    with op.batch_alter_table("todos") as b:
        b.alter_column("due", existing_type=sa.String(10), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("todos") as b:
        b.alter_column("due", existing_type=sa.String(10), nullable=True)
