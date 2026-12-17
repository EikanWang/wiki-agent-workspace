"""Validate & Improve: per-target discussions, cases with criteria and holdouts, sessions, isolated candidates,
case results, history and request receipts

Revision ID: 0039_validate_improve
Revises: 0038_todo_deadlines
"""
from alembic import op
import sqlalchemy as sa

revision = "0039_validate_improve"
down_revision = "0038_todo_deadlines"
branch_labels = None
depends_on = None


def _target_fk() -> sa.Column:
    return sa.Column("target_id", sa.String(32), sa.ForeignKey("vi_targets.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "vi_targets",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("ref_key", sa.Text(), nullable=False, unique=True),
        sa.Column("ref_json", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("store", sa.Text(), nullable=True),
        sa.Column("project", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("agent_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("schedule_json", sa.Text(), nullable=True),
        sa.Column("created", sa.Float(), nullable=False),
        sa.Column("updated", sa.Float(), nullable=False),
    )
    op.create_table(
        "vi_messages",
        sa.Column("id", sa.String(32), primary_key=True),
        _target_fk(),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(8), nullable=False),
        sa.Column("mode", sa.String(12), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("data_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("session_id", sa.String(32), nullable=True),
        sa.Column("created", sa.Float(), nullable=False),
        sa.UniqueConstraint("target_id", "seq", name="uq_vi_messages_seq"),
    )
    op.create_index("ix_vi_messages_target_id", "vi_messages", ["target_id"])
    op.create_table(
        "vi_cases",
        sa.Column("id", sa.String(32), primary_key=True),
        _target_fk(),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("input_json", sa.Text(), nullable=False),
        sa.Column("criteria_json", sa.Text(), nullable=False),
        sa.Column("holdout", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("deleted", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created", sa.Float(), nullable=False),
        sa.Column("updated", sa.Float(), nullable=False),
    )
    op.create_index("ix_vi_cases_target_id", "vi_cases", ["target_id"])
    op.create_table(
        "vi_sessions",
        sa.Column("id", sa.String(32), primary_key=True),
        _target_fk(),
        sa.Column("mode", sa.String(12), nullable=False),
        sa.Column("trigger", sa.String(10), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("phase", sa.String(12), nullable=True),
        sa.Column("max_iterations", sa.Integer(), nullable=False),
        sa.Column("iteration", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("best_candidate_id", sa.String(32), nullable=True),
        sa.Column("data_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created", sa.Float(), nullable=False),
        sa.Column("updated", sa.Float(), nullable=False),
        sa.Column("finished", sa.Float(), nullable=True),
    )
    op.create_index("ix_vi_sessions_target_id", "vi_sessions", ["target_id"])
    op.create_table(
        "vi_candidates",
        sa.Column("id", sa.String(32), primary_key=True),
        _target_fk(),
        sa.Column("session_id", sa.String(32), nullable=True),
        sa.Column("iteration", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("base_json", sa.Text(), nullable=False),
        sa.Column("base_digest", sa.String(128), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("definition_json", sa.Text(), nullable=False),
        sa.Column("data_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created", sa.Float(), nullable=False),
    )
    op.create_index("ix_vi_candidates_target_id", "vi_candidates", ["target_id"])
    op.create_table(
        "vi_results",
        sa.Column("id", sa.String(32), primary_key=True),
        _target_fk(),
        sa.Column("case_id", sa.String(32), nullable=False),
        sa.Column("case_generation", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(32), nullable=True),
        sa.Column("subject", sa.String(10), nullable=False),
        sa.Column("candidate_id", sa.String(32), nullable=True),
        sa.Column("holdout", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("digest", sa.String(128), nullable=False),
        sa.Column("verdict", sa.String(8), nullable=False),
        sa.Column("data_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created", sa.Float(), nullable=False),
    )
    op.create_index("ix_vi_results_target_id", "vi_results", ["target_id"])
    op.create_index("ix_vi_results_case_id", "vi_results", ["case_id"])
    op.create_table(
        "vi_history",
        sa.Column("id", sa.String(32), primary_key=True),
        _target_fk(),
        sa.Column("at", sa.Float(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("data_json", sa.Text(), nullable=False, server_default="{}"),
    )
    op.create_index("ix_vi_history_target_id", "vi_history", ["target_id"])
    op.create_table(
        "vi_receipts",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("body_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.Integer(), nullable=False),
        sa.Column("response_json", sa.Text(), nullable=False),
        sa.Column("created", sa.Float(), nullable=False),
    )


def downgrade() -> None:
    for t in ("vi_receipts", "vi_history", "vi_results", "vi_candidates", "vi_sessions", "vi_cases", "vi_messages",
              "vi_targets"):
        op.drop_table(t)
