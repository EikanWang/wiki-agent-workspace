"""workflows: versioned definitions and their layouts, durable runs (transitions, operations, artifacts, waits,
events), agent invocation records, private traces and role memory

Revision ID: 0029_workflows
Revises: 0028_answer_format
"""
from alembic import op
import sqlalchemy as sa

revision = "0029_workflows"
down_revision = "0028_answer_format"
branch_labels = None
depends_on = None


def _run_fk() -> sa.Column:
    return sa.Column("run_id", sa.String(36), sa.ForeignKey("wf_runs.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "wf_definitions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("wf_id", sa.String(64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("definition_json", sa.Text(), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("wf_id", "revision", name="uq_wf_definitions_rev"),
    )
    op.create_index("ix_wf_definitions_wf_id", "wf_definitions", ["wf_id"])
    op.create_table(
        "wf_layouts",
        sa.Column("wf_id", sa.String(64), primary_key=True),
        sa.Column("layout_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "wf_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("wf_id", sa.String(64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("definition_json", sa.Text(), nullable=False),
        sa.Column("resolved_json", sa.Text(), nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("fixture", sa.Text(), nullable=True),
        sa.Column("adapter_json", sa.Text(), nullable=False),
        sa.Column("world_json", sa.Text(), nullable=True),
        sa.Column("inputs_json", sa.Text(), nullable=False),
        sa.Column("state_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("exit_reason", sa.String(64), nullable=True),
        sa.Column("error_code", sa.String(40), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("loop_node", sa.String(40), nullable=True),
        sa.Column("node", sa.String(40), nullable=True),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("output_json", sa.Text(), nullable=True),
        sa.Column("autopilot", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_runs_wf_id", "wf_runs", ["wf_id"])
    op.create_table(
        "wf_transitions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _run_fk(),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("loop_node", sa.String(40), nullable=True),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("node", sa.String(40), nullable=True),
        sa.Column("handler", sa.String(64), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("op_id", sa.String(80), nullable=True),
        sa.Column("outcome", sa.String(64), nullable=True),
        sa.Column("route_json", sa.Text(), nullable=True),
        sa.Column("patch_json", sa.Text(), nullable=True),
        sa.Column("decision_json", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
    )
    op.create_index("ix_wf_transitions_run_id", "wf_transitions", ["run_id"])
    op.create_table(
        "wf_operations",
        sa.Column("op_id", sa.String(80), primary_key=True),
        _run_fk(),
        sa.Column("node", sa.String(40), nullable=False),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("handler", sa.String(64), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("external_json", sa.Text(), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_operations_run_id", "wf_operations", ["run_id"])
    op.create_table(
        "wf_artifacts",
        sa.Column("id", sa.String(36), primary_key=True),
        _run_fk(),
        sa.Column("op_id", sa.String(80), nullable=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("ref", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("node", sa.String(40), nullable=True),
        sa.Column("roles_json", sa.Text(), nullable=False),
        sa.Column("data_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("run_id", "kind", "ref", name="uq_wf_artifacts_ref"),
    )
    op.create_index("ix_wf_artifacts_run_id", "wf_artifacts", ["run_id"])
    op.create_table(
        "wf_waits",
        sa.Column("id", sa.String(36), primary_key=True),
        _run_fk(),
        sa.Column("op_id", sa.String(80), nullable=False),
        sa.Column("node", sa.String(40), nullable=False),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("channel", sa.String(48), nullable=False),
        sa.Column("correlation_json", sa.Text(), nullable=False),
        sa.Column("deadline", sa.Float(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("event_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_waits_run_id", "wf_waits", ["run_id"])
    op.create_table(
        "wf_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("channel", sa.String(48), nullable=False),
        sa.Column("dedupe_key", sa.String(64), nullable=False, unique=True),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(14), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("wait_id", sa.String(36), nullable=True),
        sa.Column("deliveries", sa.Integer(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("handled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_events_type", "wf_events", ["type"])
    op.create_index("ix_wf_events_run_id", "wf_events", ["run_id"])
    op.create_table(
        "wf_invocations",
        sa.Column("id", sa.String(36), primary_key=True),
        _run_fk(),
        sa.Column("op_id", sa.String(80), nullable=False),
        sa.Column("node", sa.String(40), nullable=False),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(64), nullable=False),
        sa.Column("skill_ref", sa.String(80), nullable=False),
        sa.Column("skill_sha256", sa.String(64), nullable=False),
        sa.Column("tools_json", sa.Text(), nullable=False),
        sa.Column("artifacts_json", sa.Text(), nullable=False),
        sa.Column("authz_json", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_invocations_run_id", "wf_invocations", ["run_id"])
    op.create_table(
        "wf_traces",
        sa.Column("invocation_id", sa.String(36), primary_key=True),
        _run_fk(),
        sa.Column("request_json", sa.Text(), nullable=False),
        sa.Column("replies_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_traces_run_id", "wf_traces", ["run_id"])
    op.create_table(
        "wf_memory",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("wf_runs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role", sa.String(64), primary_key=True),
        sa.Column("notes_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    for t in ("wf_memory", "wf_traces", "wf_invocations", "wf_events", "wf_waits", "wf_artifacts", "wf_operations",
              "wf_transitions", "wf_runs", "wf_layouts", "wf_definitions"):
        op.drop_table(t)
