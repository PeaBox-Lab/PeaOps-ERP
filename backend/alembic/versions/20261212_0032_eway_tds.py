"""Add e-way bill records, TDS rate configuration and payment withholding columns.

Revision ID: 20261212_0032
Revises: 20261212_0031
"""
import sqlalchemy as sa

from alembic import op

revision = '20261212_0032'
down_revision = '20261212_0031'
branch_labels = None
depends_on = None


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _add(table: str, column) -> None:
    if table not in _tables() or column.name in _columns(table):
        return
    if op.get_bind().dialect.name == 'sqlite':
        # Batch recreation cannot re-add unnamed FKs reliably (see 0025);
        # the model declares the FK for fresh databases.
        plain = sa.Column(column.name, column.type, nullable=column.nullable,
                          server_default=column.server_default, index=column.index)
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(plain)
    else:
        op.add_column(table, column)


def _drop(table: str, name: str) -> None:
    if table not in _tables() or name not in _columns(table):
        return
    if op.get_bind().dialect.name == 'sqlite':
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column(name)
    else:
        op.drop_column(table, name)


def upgrade() -> None:
    if 'eway_bill_records' not in _tables():
        op.create_table(
            'eway_bill_records',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id'), nullable=False),
            sa.Column('delivery_id', sa.Integer(), sa.ForeignKey('sales_deliveries.id'), nullable=False),
            sa.Column('status', sa.String(20), nullable=False, server_default='draft'),
            sa.Column('ewb_no', sa.String(40), nullable=True),
            sa.Column('valid_up_to', sa.String(40), nullable=True),
            sa.Column('payload_json', sa.Text(), nullable=False, server_default=''),
            sa.Column('error_message', sa.Text(), nullable=False, server_default=''),
            sa.Column('generated_at', sa.DateTime(), nullable=True),
            sa.Column('cancelled_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'delivery_id', name='uq_eway_company_delivery'),
        )
        op.create_index('ix_eway_bill_records_company_id', 'eway_bill_records', ['company_id'])
        op.create_index('ix_eway_bill_records_delivery_id', 'eway_bill_records', ['delivery_id'])

    if 'tds_rates' not in _tables():
        op.create_table(
            'tds_rates',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id'), nullable=False),
            sa.Column('section', sa.String(20), nullable=False),
            sa.Column('rate_pct', sa.Numeric(8, 4), nullable=False),
            sa.Column('threshold_amount', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0')),
            sa.Column('nature_of_payment', sa.Text(), nullable=False, server_default=''),
            sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'section', name='uq_tds_rate_company_section'),
        )
        op.create_index('ix_tds_rates_company_id', 'tds_rates', ['company_id'])

    _add('payments', sa.Column('tds_section', sa.String(20), nullable=False, server_default=''))
    _add('payments', sa.Column('tds_rate_pct', sa.Numeric(8, 4), nullable=False, server_default=sa.text('0')))
    _add('payments', sa.Column('tds_amount', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0')))
    _add('payments', sa.Column('challan_ref', sa.String(80), nullable=True))
    _add('posting_profiles', sa.Column('tax_withheld_account_id', sa.Integer(),
                                       sa.ForeignKey('accounts.id', ondelete='SET NULL'), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    _drop('posting_profiles', 'tax_withheld_account_id')
    for name in ('challan_ref', 'tds_amount', 'tds_rate_pct', 'tds_section'):
        _drop('payments', name)
    for table, indexes in (('tds_rates', ['ix_tds_rates_company_id']),
                           ('eway_bill_records', ['ix_eway_bill_records_delivery_id',
                                                  'ix_eway_bill_records_company_id'])):
        if table not in _tables():
            continue
        existing = {idx['name'] for idx in sa.inspect(bind).get_indexes(table)}
        for index in indexes:
            if index in existing:
                op.drop_index(index, table_name=table)
        op.drop_table(table)
