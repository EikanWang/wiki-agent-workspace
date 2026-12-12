"""workflow releases: a run pins its registry release and keeps engine-owned records (ledger) and its sealed output
apart from its state; the event inbox records the authenticated provider account, delivery id, inbox order and
commit time; durable intents of external effects; immutable source-adapter audit records

Revision ID: 0030_workflow_releases
Revises: 0029_workflows
"""
from alembic import op
import sqlalchemy as sa

revision = "0030_workflow_releases"
down_revision = "0029_workflows"
branch_labels = None
depends_on = None


def _run_fk() -> sa.Column:
    return sa.Column("run_id", sa.String(36), sa.ForeignKey("wf_runs.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    with op.batch_alter_table("wf_runs") as b:
        b.add_column(sa.Column("release", sa.String(40), nullable=True))
        b.add_column(sa.Column("ledger_json", sa.Text(), nullable=True))
        b.add_column(sa.Column("seal_json", sa.Text(), nullable=True))
    with op.batch_alter_table("wf_events") as b:
        b.add_column(sa.Column("provider_account", sa.String(200), nullable=True))
        b.add_column(sa.Column("delivery_id", sa.String(200), nullable=True))
        b.add_column(sa.Column("inbox_seq", sa.Integer(), nullable=True))
        b.add_column(sa.Column("committed_at", sa.Float(), nullable=True))
    op.create_table(
        "wf_intents",
        sa.Column("key", sa.String(200), primary_key=True),
        _run_fk(),
        sa.Column("op_id", sa.String(80), nullable=False),
        sa.Column("effect", sa.String(64), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("how", sa.String(12), nullable=True),
        sa.Column("identity_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_intents_run_id", "wf_intents", ["run_id"])
    op.create_table(
        "wf_audit",
        sa.Column("id", sa.String(36), primary_key=True),
        _run_fk(),
        sa.Column("op_id", sa.String(80), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(64), nullable=False),
        sa.Column("binding", sa.Text(), nullable=False),
        sa.Column("action", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("at", sa.Float(), nullable=False),
        sa.Column("data_json", sa.Text(), nullable=False),
    )
    op.create_index("ix_wf_audit_run_id", "wf_audit", ["run_id"])


def downgrade() -> None:
    op.drop_table("wf_audit")
    op.drop_table("wf_intents")
    with op.batch_alter_table("wf_events") as b:
        for c in ("committed_at", "inbox_seq", "delivery_id", "provider_account"):
            b.drop_column(c)
    with op.batch_alter_table("wf_runs") as b:
        for c in ("seal_json", "ledger_json", "release"):
            b.drop_column(c)
