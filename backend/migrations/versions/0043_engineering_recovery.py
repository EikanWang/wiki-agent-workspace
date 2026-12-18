"""Keep the verified target, PR observations and scheduling state across reconciliation."""
from alembic import op
import sqlalchemy as sa

revision = "0043_engineering_recovery"
down_revision = "0042_engineering_limits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("verified_base", "pr_base", "closed_from", "feedback_events"):
        op.add_column("engineering_items", sa.Column(name, sa.Text(), nullable=False,
                                                   server_default="[]" if name == "feedback_events" else ""))
    for name in ('merge_queued', 'issue_closed', 'publication_started'):
        op.add_column('engineering_items', sa.Column(name, sa.Boolean(), nullable=False, server_default='0'))


def downgrade() -> None:
    for name in ("verified_base", "pr_base", "closed_from", "feedback_events", "merge_queued", 'issue_closed', 'publication_started'):
        op.drop_column("engineering_items", name)
