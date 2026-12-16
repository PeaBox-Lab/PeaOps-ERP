"""Add service/support tickets with SLA tracking and comments.

Revision ID: 20261212_0028
Revises: 20261205_0027
"""
import sqlalchemy as sa

from alembic import op

revision = '20261212_0028'
down_revision = '20261205_0027'
branch_labels = None
depends_on = None

TICKETS = 'service_tickets'
COMMENTS = 'service_ticket_comments'


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if TICKETS not in _tables():
        op.create_table(
            TICKETS,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id'), nullable=False),
            sa.Column('number', sa.String(40), nullable=False),
            sa.Column('subject', sa.String(200), nullable=False),
            sa.Column('description', sa.Text(), nullable=False, server_default=''),
            sa.Column('category', sa.String(60), nullable=False, server_default='general'),
            sa.Column('priority', sa.String(20), nullable=False, server_default='medium'),
            sa.Column('status', sa.String(20), nullable=False, server_default='open'),
            sa.Column('customer_id', sa.Integer(), sa.ForeignKey('parties.id'), nullable=True),
            sa.Column('assigned_to', sa.String(120), nullable=False, server_default=''),
            sa.Column('created_by', sa.String(120), nullable=False, server_default='system'),
            sa.Column('sla_response_due', sa.DateTime(), nullable=True),
            sa.Column('sla_resolution_due', sa.DateTime(), nullable=True),
            sa.Column('first_response_at', sa.DateTime(), nullable=True),
            sa.Column('resolved_at', sa.DateTime(), nullable=True),
            sa.Column('closed_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'number', name='uq_service_ticket_company_number'),
        )
        op.create_index('ix_service_tickets_company_id', TICKETS, ['company_id'])
        op.create_index('ix_service_tickets_number', TICKETS, ['number'])
        op.create_index('ix_service_tickets_priority', TICKETS, ['priority'])
        op.create_index('ix_service_tickets_status', TICKETS, ['status'])
        op.create_index('ix_service_tickets_customer_id', TICKETS, ['customer_id'])
    if COMMENTS not in _tables():
        op.create_table(
            COMMENTS,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('ticket_id', sa.Integer(),
                      sa.ForeignKey(TICKETS + '.id', ondelete='CASCADE'), nullable=False),
            sa.Column('author', sa.String(120), nullable=False, server_default='system'),
            sa.Column('body', sa.Text(), nullable=False),
            sa.Column('internal', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_service_ticket_comments_ticket_id', COMMENTS, ['ticket_id'])


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables()
    for table, indexes in ((COMMENTS, ['ix_service_ticket_comments_ticket_id']),
                           (TICKETS, ['ix_service_tickets_customer_id', 'ix_service_tickets_status',
                                      'ix_service_tickets_priority', 'ix_service_tickets_number',
                                      'ix_service_tickets_company_id'])):
        if table not in tables:
            continue
        existing = {idx['name'] for idx in sa.inspect(bind).get_indexes(table)}
        for index in indexes:
            if index in existing:
                op.drop_index(index, table_name=table)
        op.drop_table(table)
