"""Add wip_cost to work orders for manufacturing issue/receipt costing.

Revision ID: 20261205_0027
Revises: 20261205_0026

Component issues accumulate their inventory value in ``wip_cost``; the
finished-goods receipt consumes it (unit cost = wip / produced quantity).
"""
import sqlalchemy as sa

from alembic import op

revision = '20261205_0027'
down_revision = '20261205_0026'
branch_labels = None
depends_on = None

TABLE = 'work_orders'


def _columns():
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}


def upgrade() -> None:
    if TABLE not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    if 'wip_cost' in _columns():
        return
    column = sa.Column('wip_cost', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0'))
    if op.get_bind().dialect.name == 'sqlite':
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.add_column(column)
    else:
        op.add_column(TABLE, column)


def downgrade() -> None:
    if TABLE not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    if 'wip_cost' not in _columns():
        return
    if op.get_bind().dialect.name == 'sqlite':
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.drop_column('wip_cost')
    else:
        op.drop_column(TABLE, 'wip_cost')
