"""Add project milestones and time-entry invoice linkage.

Revision ID: 20261205_0026
Revises: 20261205_0025

Projects gain milestones (named checkpoints with optional value/due date
and achieved tracking). Time entries gain a nullable ``invoice_id`` so
billable-time invoicing can trace which entries were billed on which
invoice (the status transition recorded -> invoiced alone loses the link).
"""
import sqlalchemy as sa

from alembic import op

revision = '20261205_0026'
down_revision = '20261205_0025'
branch_labels = None
depends_on = None

TABLE = 'project_milestones'


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if TABLE not in _tables():
        op.create_table(
            TABLE,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(),
                      sa.ForeignKey('companies.id', ondelete='CASCADE'), nullable=False),
            sa.Column('project_id', sa.Integer(),
                      sa.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False),
            sa.Column('name', sa.String(200), nullable=False),
            sa.Column('due_date', sa.Date(), nullable=True),
            sa.Column('amount', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0')),
            sa.Column('status', sa.String(20), nullable=False, server_default='open'),
            sa.Column('achieved_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_project_milestones_company_id', TABLE, ['company_id'])
        op.create_index('ix_project_milestones_project_id', TABLE, ['project_id'])

    if 'project_time_entries' in _tables() and 'invoice_id' not in _columns('project_time_entries'):
        if op.get_bind().dialect.name == 'sqlite':
            with op.batch_alter_table('project_time_entries') as batch_op:
                batch_op.add_column(sa.Column('invoice_id', sa.Integer(), nullable=True))
        else:
            op.add_column('project_time_entries', sa.Column(
                'invoice_id', sa.Integer(),
                sa.ForeignKey('invoices.id', ondelete='SET NULL'), nullable=True))
        op.create_index('ix_project_time_entries_invoice_id', 'project_time_entries', ['invoice_id'])


def downgrade() -> None:
    bind = op.get_bind()
    if 'project_time_entries' in _tables() and 'invoice_id' in _columns('project_time_entries'):
        indexes = {idx['name'] for idx in sa.inspect(bind).get_indexes('project_time_entries')}
        if 'ix_project_time_entries_invoice_id' in indexes:
            op.drop_index('ix_project_time_entries_invoice_id', table_name='project_time_entries')
        if bind.dialect.name == 'sqlite':
            with op.batch_alter_table('project_time_entries') as batch_op:
                batch_op.drop_column('invoice_id')
        else:
            op.drop_column('project_time_entries', 'invoice_id')
    if TABLE in _tables():
        for index in ('ix_project_milestones_company_id', 'ix_project_milestones_project_id'):
            if index in {idx['name'] for idx in sa.inspect(bind).get_indexes(TABLE)}:
                op.drop_index(index, table_name=TABLE)
        op.drop_table(TABLE)
