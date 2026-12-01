"""agent_sessions.starred: the user's starred sessions, listed apart from the casual ones (the Agents sidebar and the
session pickers); display_name doubles as the user's name for a session (renamed in the app only)

Revision ID: 0027_session_starred
Revises: 0026_draft_finding
"""
from alembic import op
import sqlalchemy as sa

revision = "0027_session_starred"
down_revision = "0026_draft_finding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("agent_sessions") as b:
        b.add_column(sa.Column("starred", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("agent_sessions") as b:
        b.drop_column("starred")
