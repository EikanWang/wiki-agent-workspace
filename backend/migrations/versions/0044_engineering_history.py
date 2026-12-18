"""Preserve abandoned PR observations. Mission history owns feedback consumption."""
from alembic import op
import sqlalchemy as sa

revision = '0044_engineering_history'
down_revision = '0043_engineering_recovery'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('engineering_items', sa.Column('reason_code', sa.Text(), nullable=False, server_default=''))
    op.add_column('engineering_items', sa.Column('feedback_omitted', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('engineering_items', sa.Column('feedback_oversized', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('engineering_items', sa.Column('revision_instructions', sa.Text(), nullable=False, server_default=''))
    op.execute("UPDATE engineering_items SET revision_instructions = feedback WHERE status IN ('held','queued','running') AND queued_by != 'revise' AND revised_head != '' AND revised_head != 'reselect'")
    op.add_column('engineering_items', sa.Column('abandoned_prs', sa.Text(), nullable=False, server_default='[]'))
    op.drop_column('engineering_items', 'feedback_done')


def downgrade() -> None:
    op.drop_column('engineering_items', 'feedback_oversized')
    op.drop_column('engineering_items', 'revision_instructions')
    op.drop_column('engineering_items', 'feedback_omitted')
    op.drop_column('engineering_items', 'reason_code')
    op.add_column('engineering_items', sa.Column('feedback_done', sa.Text(), nullable=False, server_default='[]'))
    op.drop_column('engineering_items', 'abandoned_prs')
