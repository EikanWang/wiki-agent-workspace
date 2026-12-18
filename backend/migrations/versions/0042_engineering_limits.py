"""Per-issue token limits and the policy authorizing queued work."""
from alembic import op
import sqlalchemy as sa

revision = "0042_engineering_limits"
down_revision = "0041_engineering"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("engineering_repos", sa.Column("token_limit", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("engineering_items", sa.Column("queued_by", sa.String(8), nullable=False, server_default=""))
    op.add_column("engineering_items", sa.Column("launch_input", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("engineering_items", "launch_input")
    op.drop_column("engineering_items", "queued_by")
    op.drop_column("engineering_repos", "token_limit")
