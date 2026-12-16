"""Persist opportunity stage/probability and backfill default pipeline stages.

Revision ID: 20261205_0023
Revises: 20261204_0022

create_opportunity already accepted stage/probability but the columns did
not exist, so values were lost (and the ORM constructor rejected them).
This revision adds the columns, ensures pipeline_stage_id exists, and
seeds the default pipeline stages for every company that has none.
"""
import sqlalchemy as sa

from alembic import op

revision = '20261205_0023'
down_revision = '20261204_0022'
branch_labels = None
depends_on = None

DEFAULT_STAGES = (
    ('prospecting', 'Prospecting', 10, False, False),
    ('qualified', 'Qualified', 25, False, False),
    ('proposal', 'Proposal', 50, False, False),
    ('negotiation', 'Negotiation', 75, False, False),
    ('won', 'Won', 100, True, False),
    ('lost', 'Lost', 0, False, True),
)


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _add_column(table: str, column) -> None:
    if column.name in _columns(table):
        return
    if op.get_bind().dialect.name == 'sqlite':
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(column)
    else:
        op.add_column(table, column)


def upgrade() -> None:
    if 'opportunities' not in _tables():
        return
    _add_column('opportunities', sa.Column(
        'stage', sa.String(40), nullable=False, server_default='prospecting'))
    _add_column('opportunities', sa.Column(
        'probability', sa.Integer(), nullable=False, server_default=sa.text('10')))
    if 'pipeline_stages' in _tables() and 'pipeline_stage_id' not in _columns('opportunities'):
        _add_column('opportunities', sa.Column(
            'pipeline_stage_id', sa.Integer(),
            sa.ForeignKey('pipeline_stages.id', ondelete='SET NULL'), nullable=True))
        op.create_index('ix_opportunities_pipeline_stage_id', 'opportunities', ['pipeline_stage_id'])

    # Backfill default stages for companies that have none yet.
    if 'pipeline_stages' in _tables() and 'companies' in _tables():
        bind = op.get_bind()
        company_ids = [row[0] for row in bind.execute(sa.text('SELECT id FROM companies')).fetchall()]
        for company_id in company_ids:
            existing = bind.execute(
                sa.text('SELECT COUNT(*) FROM pipeline_stages WHERE company_id = :cid'),
                {'cid': company_id}).scalar()
            if existing:
                continue
            for idx, (code, name, probability, is_won, is_lost) in enumerate(DEFAULT_STAGES, start=1):
                bind.execute(
                    sa.text(
                        'INSERT INTO pipeline_stages '
                        '(company_id, code, name, sort_order, default_probability, is_won, is_lost) '
                        'VALUES (:cid, :code, :name, :sort_order, :probability, :is_won, :is_lost)'),
                    {'cid': company_id, 'code': code, 'name': name, 'sort_order': idx,
                     'probability': probability, 'is_won': is_won, 'is_lost': is_lost})


def downgrade() -> None:
    if 'opportunities' not in _tables():
        return
    # Seeded pipeline stages are data, not schema: they stay behind (the
    # pipeline_stages table itself is owned by 20261204_0022's downgrade).
    bind = op.get_bind()
    columns = _columns('opportunities')
    pending = [name for name in ('stage', 'probability') if name in columns]
    if not pending:
        return
    if bind.dialect.name == 'sqlite':
        with op.batch_alter_table('opportunities') as batch_op:
            for name in pending:
                batch_op.drop_column(name)
    else:
        for name in pending:
            op.drop_column('opportunities', name)
