"""threads.answer_format: the form of a conversation's answers (Markdown / HTML); message_renderings: an answer
rewritten in the other form (the per-answer MD | HTML toggle)

Revision ID: 0028_answer_format
Revises: 0027_session_starred
"""
from alembic import op
import sqlalchemy as sa

revision = "0028_answer_format"
down_revision = "0027_session_starred"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("threads") as b:
        b.add_column(sa.Column("answer_format", sa.String(16), nullable=True))
    op.create_table(
        "message_renderings",
        sa.Column("message_id", sa.String(36), sa.ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("format", sa.String(16), primary_key=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("status", sa.String(32), nullable=True),
        sa.Column("job_id", sa.String(36), nullable=True),
        sa.Column("shown", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("message_renderings")
    with op.batch_alter_table("threads") as b:
        b.drop_column("answer_format")
