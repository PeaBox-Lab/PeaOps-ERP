"""Add pipeline stages and tasks for CRM depth.

Revision ID: 20261204_0022
Revises: 20261203_0011
"""
from alembic import op
import sqlalchemy as sa

revision = '20261204_0022'
down_revision = '20261203_0011'
branch_labels = None
depends_on = None

PIPELINE_TABLE = 'pipeline_stages'
TASK_TABLE = 'tasks'

DEFAULT_STAGES = (
    ('prospecting', 'Prospecting', 10),
    ('qualified', 'Qualified', 25),
    ('proposal', 'Proposal', 50),
    ('negotiation', 'Negotiation', 75),
    ('won', 'Won', 100),
    ('lost', 'Lost', 0),
)


def _table_exists(name: str) -> bool:
    return name in {t for t in sa.inspect(op.get_bind()).get_table_names()}


def upgrade() -> None:
    if not _table_exists(PIPELINE_TABLE):
        op.create_table(
            PIPELINE_TABLE,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(),
                      sa.ForeignKey('companies.id', ondelete='CASCADE'), nullable=False),
            sa.Column('code', sa.String(30), nullable=False),
            sa.Column('name', sa.String(80), nullable=False),
            sa.Column('sort_order', sa.Integer(), nullable=False, server_default=sa.text('1')),
            sa.Column('default_probability', sa.Integer(), nullable=False, server_default=sa.text('10')),
            sa.Column('is_won', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('is_lost', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.UniqueConstraint('company_id', 'code', name='uq_pipeline_stages_company_code'),
        )
        op.create_index('ix_pipeline_stages_company_id', PIPELINE_TABLE, ['company_id'])

    if not _table_exists(TASK_TABLE):
        op.create_table(
            TASK_TABLE,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(),
                      sa.ForeignKey('companies.id', ondelete='CASCADE'), nullable=False),
            sa.Column('lead_id', sa.Integer(),
                      sa.ForeignKey('leads.id', ondelete='SET NULL'), nullable=True),
            sa.Column('opportunity_id', sa.Integer(),
                      sa.ForeignKey('opportunities.id', ondelete='SET NULL'), nullable=True),
            sa.Column('title', sa.String(200), nullable=False),
            sa.Column('description', sa.Text(), nullable=True),
            sa.Column('due_date', sa.Date(), nullable=True),
            sa.Column('estimated_hours', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('status', sa.String(20), nullable=False, server_default='open'),
            sa.Column('assigned_to', sa.String(120), nullable=True, server_default='system'),
            sa.Column('completed_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_tasks_company_id', TASK_TABLE, ['company_id'])
        op.create_index('ix_tasks_lead_id', TASK_TABLE, ['lead_id'])
        op.create_index('ix_tasks_opportunity_id', TASK_TABLE, ['opportunity_id'])

    if 'pipeline_stage_id' not in {col['name'] for col in sa.inspect(op.get_bind()).get_columns('opportunities')}:
        bind = op.get_bind()
        if bind.dialect.name == 'sqlite':
            with op.batch_alter_table('opportunities') as batch_op:
                batch_op.add_column(sa.Column('pipeline_stage_id', sa.Integer(),
                                              nullable=True))
        else:
            op.add_column('opportunities',
                          sa.Column('pipeline_stage_id', sa.Integer(),
                                    sa.ForeignKey('pipeline_stages.id', ondelete='SET NULL'),
                                    nullable=True))
        op.create_index('ix_opportunities_pipeline_stage_id', 'opportunities', ['pipeline_stage_id'])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = {col['name'] for col in insp.get_columns('opportunities')}
    if 'pipeline_stage_id' in columns:
        # Explicitly drop the index first to avoid batch re-creation issues
        indexes = {idx['name'] for idx in insp.get_indexes('opportunities')}
        if 'ix_opportunities_pipeline_stage_id' in indexes:
            op.drop_index('ix_opportunities_pipeline_stage_id', table_name='opportunities')
        with op.batch_alter_table('opportunities') as batch_op:
            batch_op.drop_column('pipeline_stage_id')
    for table, index in (
        (TASK_TABLE, 'ix_tasks_company_id'),
        (TASK_TABLE, 'ix_tasks_lead_id'),
        (TASK_TABLE, 'ix_tasks_opportunity_id'),
        (PIPELINE_TABLE, 'ix_pipeline_stages_company_id'),
    ):
        if _table_exists(table):
            insp = sa.inspect(op.get_bind())
            if index in {idx['name'] for idx in insp.get_indexes(table)}:
                op.drop_index(index, table_name=table)
    if _table_exists(TASK_TABLE):
        op.drop_table(TASK_TABLE)
    if _table_exists(PIPELINE_TABLE):
        op.drop_table(PIPELINE_TABLE)
