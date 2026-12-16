"""Inventory depth: lot register with expiry, costing method on policies,
and cycle counts.

Revision ID: 20261212_0029
Revises: 20261212_0028
"""
import sqlalchemy as sa

from alembic import op

revision = '20261212_0029'
down_revision = '20261212_0028'
branch_labels = None
depends_on = None

LOTS = 'inventory_lots'
COUNTS = 'inventory_cycle_counts'


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if 'inventory_policies' in _tables() and 'costing_method' not in _columns('inventory_policies'):
        column = sa.Column('costing_method', sa.String(20), nullable=False, server_default='weighted_average')
        if op.get_bind().dialect.name == 'sqlite':
            with op.batch_alter_table('inventory_policies') as batch_op:
                batch_op.add_column(column)
        else:
            op.add_column('inventory_policies', column)

    if LOTS not in _tables():
        op.create_table(
            LOTS,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id'), nullable=False),
            sa.Column('item_id', sa.Integer(), sa.ForeignKey('items.id'), nullable=False),
            sa.Column('warehouse_id', sa.Integer(), sa.ForeignKey('warehouses.id'), nullable=False),
            sa.Column('lot_number', sa.String(80), nullable=False),
            sa.Column('initial_quantity', sa.Numeric(18, 4), nullable=False),
            sa.Column('remaining_quantity', sa.Numeric(18, 4), nullable=False),
            sa.Column('unit_cost', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0')),
            sa.Column('expiry_date', sa.Date(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'item_id', 'warehouse_id', 'lot_number',
                                name='uq_inventory_lot_scope_number'),
        )
        op.create_index('ix_inventory_lots_company_id', LOTS, ['company_id'])
        op.create_index('ix_inventory_lots_item_id', LOTS, ['item_id'])
        op.create_index('ix_inventory_lots_warehouse_id', LOTS, ['warehouse_id'])
        op.create_index('ix_inventory_lots_expiry_date', LOTS, ['expiry_date'])

    if COUNTS not in _tables():
        op.create_table(
            COUNTS,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id'), nullable=False),
            sa.Column('item_id', sa.Integer(), sa.ForeignKey('items.id'), nullable=False),
            sa.Column('warehouse_id', sa.Integer(), sa.ForeignKey('warehouses.id'), nullable=False),
            sa.Column('count_date', sa.Date(), nullable=False),
            sa.Column('system_quantity', sa.Numeric(18, 4), nullable=False),
            sa.Column('counted_quantity', sa.Numeric(18, 4), nullable=False),
            sa.Column('variance_quantity', sa.Numeric(18, 4), nullable=False),
            sa.Column('variance_value', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0')),
            sa.Column('unit_cost', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0')),
            sa.Column('movement_id', sa.Integer(), sa.ForeignKey('inventory_movements.id', ondelete='SET NULL'), nullable=True),
            sa.Column('counted_by', sa.String(120), nullable=False, server_default='system'),
            sa.Column('notes', sa.Text(), nullable=False, server_default=''),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_inventory_cycle_counts_company_id', COUNTS, ['company_id'])


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables()
    for table, indexes in ((COUNTS, ['ix_inventory_cycle_counts_company_id']),
                           (LOTS, ['ix_inventory_lots_expiry_date', 'ix_inventory_lots_warehouse_id',
                                   'ix_inventory_lots_item_id', 'ix_inventory_lots_company_id'])):
        if table not in tables:
            continue
        existing = {idx['name'] for idx in sa.inspect(bind).get_indexes(table)}
        for index in indexes:
            if index in existing:
                op.drop_index(index, table_name=table)
        op.drop_table(table)
    if 'inventory_policies' in _tables() and 'costing_method' in _columns('inventory_policies'):
        if bind.dialect.name == 'sqlite':
            with op.batch_alter_table('inventory_policies') as batch_op:
                batch_op.drop_column('costing_method')
        else:
            op.drop_column('inventory_policies', 'costing_method')
