"""Preserve abandoned PR observations. Mission history owns feedback consumption."""
from alembic import op
import sqlalchemy as sa

revision = '0044_engineering_history'
down_revision = '0043_engineering_recovery'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('engineering_items', sa.Column('abandoned_prs', sa.Text(), nullable=False, server_default='[]'))
    op.drop_column('engineering_items', 'feedback_done')


def downgrade() -> None:
    op.add_column('engineering_items', sa.Column('feedback_done', sa.Text(), nullable=False, server_default='[]'))
    op.drop_column('engineering_items', 'abandoned_prs')
