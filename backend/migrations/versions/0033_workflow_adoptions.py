"""component library: the receipt of each committed Skill adoption (an identical retry returns it)

Revision ID: 0033_workflow_adoptions
Revises: 0032_workflow_drafts
"""
from alembic import op
import sqlalchemy as sa

revision = "0033_workflow_adoptions"
down_revision = "0032_workflow_drafts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wf_adoptions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("request_id", sa.String(64), nullable=False, unique=True),
        sa.Column("wf_id", sa.String(64), nullable=False),
        sa.Column("from_revision", sa.Integer(), nullable=False),
        sa.Column("to_revision", sa.Integer(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("receipt_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_adoptions_wf_id", "wf_adoptions", ["wf_id"])


def downgrade() -> None:
    op.drop_index("ix_wf_adoptions_wf_id", table_name="wf_adoptions")
    op.drop_table("wf_adoptions")
