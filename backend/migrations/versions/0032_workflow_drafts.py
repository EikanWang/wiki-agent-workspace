"""native workflows: the unpublished working copy of a graph (an incomplete draft is kept, never run)

Revision ID: 0032_workflow_drafts
Revises: 0031_native_data
"""
from alembic import op
import sqlalchemy as sa

revision = "0032_workflow_drafts"
down_revision = "0031_native_data"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wf_drafts",
        sa.Column("wf_id", sa.String(64), primary_key=True),
        sa.Column("definition_json", sa.Text(), nullable=False),
        sa.Column("layout_json", sa.Text(), nullable=True),
        sa.Column("base_revision", sa.Integer(), nullable=True),
        sa.Column("token", sa.String(36), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("wf_drafts")
