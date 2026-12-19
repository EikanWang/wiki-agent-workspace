"""The Agent Studio workspace (store) of each repository's team. Empty: the configured Studio store."""
from alembic import op
import sqlalchemy as sa

revision = "0045_engineering_studio_store"
down_revision = "0044_engineering_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("engineering_repos", sa.Column("studio_store", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("engineering_repos", "studio_store")
