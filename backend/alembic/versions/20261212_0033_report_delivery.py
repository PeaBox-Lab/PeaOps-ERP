"""Add scheduled-report email delivery tracking.

Revision ID: 20261212_0033
Revises: 20261212_0032
"""
import sqlalchemy as sa

from alembic import op

revision = '20261212_0033'
down_revision = '20261212_0032'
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
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(sa.Column(column.name, column.type, nullable=column.nullable,
                                          server_default=column.server_default))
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
    _add('saved_reports', sa.Column('delivery_email', sa.String(200), nullable=True))
    _add('report_runs', sa.Column('delivery_status', sa.String(20), nullable=False, server_default=''))
    _add('report_runs', sa.Column('delivered_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    _drop('report_runs', 'delivered_at')
    _drop('report_runs', 'delivery_status')
    _drop('saved_reports', 'delivery_email')
