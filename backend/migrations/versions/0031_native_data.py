"""native workflows: immutable data versions of a run, versioned inputs and examples of a workflow, and the captured
agent input and Skill loader receipt of an invocation

Revision ID: 0031_native_data
Revises: 0030_workflow_releases
"""
from alembic import op
import sqlalchemy as sa

revision = "0031_native_data"
down_revision = "0030_workflow_releases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("wf_invocations") as b:
        b.add_column(sa.Column("input_json", sa.Text(), nullable=True))
        b.add_column(sa.Column("input_sha256", sa.String(64), nullable=True))
        b.add_column(sa.Column("loader_json", sa.Text(), nullable=True))
    op.create_table(
        "wf_data",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("wf_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("data_id", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(200), nullable=False),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("type_name", sa.String(64), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("node", sa.String(64), nullable=True),
        sa.Column("port", sa.String(64), nullable=True),
        sa.Column("op_id", sa.String(200), nullable=True),
        sa.Column("value_ref", sa.String(36), nullable=True),
        sa.Column("origin", sa.String(12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("run_id", "seq", name="uq_wf_data_seq"),
    )
    op.create_index("ix_wf_data_run_id", "wf_data", ["run_id"])
    op.create_table(
        "wf_values",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("wf_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("type_name", sa.String(64), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False),
        sa.Column("origin", sa.String(12), nullable=False),
        sa.Column("base_id", sa.String(36), nullable=True),
        sa.Column("source_run", sa.String(36), nullable=True),
        sa.Column("source_data", sa.String(36), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("wf_id", "name", "version", name="uq_wf_values_version"),
    )
    op.create_index("ix_wf_values_wf_id", "wf_values", ["wf_id"])


def downgrade() -> None:
    op.drop_table("wf_values")
    op.drop_table("wf_data")
    with op.batch_alter_table("wf_invocations") as b:
        for c in ("loader_json", "input_sha256", "input_json"):
            b.drop_column(c)
