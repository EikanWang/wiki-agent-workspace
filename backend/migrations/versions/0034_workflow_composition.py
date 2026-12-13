"""workflow composition: a child invocation is a run with its parent, root, call key (the caller's operation), call
depth and lexical call path; a caller consumes each sealed child result once (wf_returns); every executable node
activation of a root invocation and its descendants is charged once against the root's work budget (wf_charges)

Revision ID: 0034_workflow_composition
Revises: 0033_workflow_adoptions
"""
from alembic import op
import sqlalchemy as sa

revision = "0034_workflow_composition"
down_revision = "0033_workflow_adoptions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("wf_runs") as b:
        b.add_column(sa.Column("parent_id", sa.String(36), nullable=True))
        b.add_column(sa.Column("root_id", sa.String(36), nullable=True))
        b.add_column(sa.Column("call_key", sa.String(80), nullable=True))
        b.add_column(sa.Column("depth", sa.Integer(), nullable=False, server_default="1"))
        b.add_column(sa.Column("call_path", sa.Text(), nullable=True))
        b.create_unique_constraint("uq_wf_runs_call_key", ["call_key"])
    op.create_index("ix_wf_runs_parent_id", "wf_runs", ["parent_id"])
    op.create_index("ix_wf_runs_root_id", "wf_runs", ["root_id"])
    op.create_table(
        "wf_returns",
        sa.Column("child_run_id", sa.String(36), primary_key=True),
        sa.Column("parent_run_id", sa.String(36), sa.ForeignKey("wf_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("op_id", sa.String(80), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("parent_seq", sa.Integer(), nullable=False),
        sa.Column("duplicates", sa.Integer(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_returns_parent_run_id", "wf_returns", ["parent_run_id"])
    op.create_table(
        "wf_charges",
        sa.Column("op_id", sa.String(80), primary_key=True),
        sa.Column("root_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("wf_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("node", sa.String(64), nullable=False),
        sa.Column("charged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_charges_root_id", "wf_charges", ["root_id"])
    op.create_index("ix_wf_charges_run_id", "wf_charges", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_wf_charges_run_id", table_name="wf_charges")
    op.drop_index("ix_wf_charges_root_id", table_name="wf_charges")
    op.drop_table("wf_charges")
    op.drop_index("ix_wf_returns_parent_run_id", table_name="wf_returns")
    op.drop_table("wf_returns")
    op.drop_index("ix_wf_runs_root_id", table_name="wf_runs")
    op.drop_index("ix_wf_runs_parent_id", table_name="wf_runs")
    with op.batch_alter_table("wf_runs") as b:
        b.drop_constraint("uq_wf_runs_call_key", type_="unique")
        for c in ("call_path", "depth", "call_key", "root_id", "parent_id"):
            b.drop_column(c)
