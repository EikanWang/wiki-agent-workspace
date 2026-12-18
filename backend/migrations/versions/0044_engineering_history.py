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
    # Before claim the explicit Revise transition supplied the diagnostic. After claim
    # queued_by has been cleared; only the matching undelivered mission identifies its source.
    op.execute("""UPDATE engineering_items AS i SET revision_instructions = feedback
        WHERE queued_by = '' AND feedback != '' AND revised_head != 'reselect' AND (
            (status = 'queued' AND detail = 'Revision queued') OR
            (status = 'running' AND mission_id = '' AND run_key != '' AND
             (SELECT count(*) = 1 AND min(
                  json_extract(m.value, '$.authority') = 'owner' AND json_extract(m.value, '$.kind') = 'revision'
                  AND json_extract(m.value, '$.mission_id') = '' AND json_extract(m.value, '$.status') = 'launching'
                  AND json_extract(m.value, '$.run_key') = i.run_key AND json_type(m.value, '$.events') = 'array'
                  AND json_array_length(m.value, '$.events') = 0)
              FROM json_each(CASE WHEN json_valid(i.missions) THEN i.missions ELSE '[]' END) m
              WHERE CASE WHEN m.type = 'object' THEN json_extract(m.value, '$.attempt') = i.attempt ELSE 0 END)))""")
    op.add_column('engineering_items', sa.Column('abandoned_prs', sa.Text(), nullable=False, server_default='[]'))
    op.drop_column('engineering_items', 'feedback_done')


def downgrade() -> None:
    op.drop_column('engineering_items', 'feedback_oversized')
    op.drop_column('engineering_items', 'revision_instructions')
    op.drop_column('engineering_items', 'feedback_omitted')
    op.drop_column('engineering_items', 'reason_code')
    op.add_column('engineering_items', sa.Column('feedback_done', sa.Text(), nullable=False, server_default='[]'))
    op.drop_column('engineering_items', 'abandoned_prs')
