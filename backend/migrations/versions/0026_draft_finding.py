"""github_pr_drafts.finding: the evidence-linked finding an agent comment belongs to; .styles: the same comment in
the other comment styles (JSON, written by the agent); .style: the style chosen for that comment (else the global one)

Revision ID: 0026_draft_finding
Revises: 0025_benchmarks
"""
from alembic import op
import sqlalchemy as sa

revision = "0026_draft_finding"
down_revision = "0025_benchmarks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("github_pr_drafts") as b:
        b.add_column(sa.Column("finding", sa.String(64), nullable=True))
        b.add_column(sa.Column("styles", sa.Text, nullable=True))
        b.add_column(sa.Column("style", sa.String(16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("github_pr_drafts") as b:
        b.drop_column("style")
        b.drop_column("styles")
        b.drop_column("finding")
