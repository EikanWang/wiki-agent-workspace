"""Review learning: classify lessons (prompt, lint, test, ci) and track their enforcement (draft, warning, blocking);
an accepted revision takes over its lesson's counts once

Revision ID: 0040_lesson_enforcement
Revises: 0039_validate_improve
"""
from alembic import op
import sqlalchemy as sa

revision = "0040_lesson_enforcement"
down_revision = "0039_validate_improve"
branch_labels = None
depends_on = None

COLUMNS = ("inherited", "kind", "kind_suggested", "kind_reviewed", "enforcement", "draft", "enforcement_evidence", "false_positives")


def upgrade() -> None:
    with op.batch_alter_table("review_lessons") as b:
        b.add_column(sa.Column("inherited", sa.Boolean(), nullable=False, server_default="0"))
        b.add_column(sa.Column("kind", sa.String(8), nullable=False, server_default="prompt"))
        b.add_column(sa.Column("kind_suggested", sa.String(8), nullable=True))
        b.add_column(sa.Column("kind_reviewed", sa.Boolean(), nullable=False, server_default="0"))
        b.add_column(sa.Column("enforcement", sa.String(10), nullable=False, server_default="prompt"))
        b.add_column(sa.Column("draft", sa.Text(), nullable=False, server_default=""))
        b.add_column(sa.Column("enforcement_evidence", sa.Text(), nullable=False, server_default=""))
        b.add_column(sa.Column("false_positives", sa.Integer(), nullable=False, server_default="0"))
    # Revisions decided before this upgrade. Accepted ones (active, off) took over their lesson's counts then. A
    # rejected one may have been accepted first (then it took them over too) or never: nothing recorded which, so
    # it counts as taken over — accepted again it takes over nothing, rather than counting the lesson's reviews,
    # confirmations and cases twice. Proposed ones were never accepted in the normal flow: they take over on approval.
    op.execute("UPDATE review_lessons SET inherited = 1 WHERE replaces IS NOT NULL AND status IN ('active', 'off', 'rejected')")


def downgrade() -> None:
    with op.batch_alter_table("review_lessons") as b:
        for c in reversed(COLUMNS):
            b.drop_column(c)
