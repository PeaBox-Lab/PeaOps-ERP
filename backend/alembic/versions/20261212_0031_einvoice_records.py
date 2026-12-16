"""Add e_invoice_records for GST IRN registration persistence.

Revision ID: 20261212_0031
Revises: 20261212_0030
"""
import sqlalchemy as sa

from alembic import op

revision = '20261212_0031'
down_revision = '20261212_0030'
branch_labels = None
depends_on = None

TABLE = 'e_invoice_records'


def upgrade() -> None:
    if TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        TABLE,
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id'), nullable=False),
        sa.Column('invoice_id', sa.Integer(), sa.ForeignKey('invoices.id'), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='draft'),
        sa.Column('payload_json', sa.Text(), nullable=False, server_default=''),
        sa.Column('irn', sa.String(80), nullable=True),
        sa.Column('ack_no', sa.String(40), nullable=True),
        sa.Column('ack_date', sa.String(40), nullable=True),
        sa.Column('signed_qr_code', sa.Text(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=False, server_default=''),
        sa.Column('registered_at', sa.DateTime(), nullable=True),
        sa.Column('cancelled_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('company_id', 'invoice_id', name='uq_e_invoice_company_invoice'),
    )
    op.create_index('ix_e_invoice_records_company_id', TABLE, ['company_id'])
    op.create_index('ix_e_invoice_records_invoice_id', TABLE, ['invoice_id'])
    op.create_index('ix_e_invoice_records_status', TABLE, ['status'])


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names()):
        return
    existing = {idx['name'] for idx in sa.inspect(bind).get_indexes(TABLE)}
    for index in ('ix_e_invoice_records_status', 'ix_e_invoice_records_invoice_id', 'ix_e_invoice_records_company_id'):
        if index in existing:
            op.drop_index(index, table_name=TABLE)
    op.drop_table(TABLE)
