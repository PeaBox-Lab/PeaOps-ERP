"""Persist scheduled-report results and next-run tracking.

Revision ID: 20261212_0030
Revises: 20261212_0029
"""
import sqlalchemy as sa

from alembic import op

revision = '20261212_0030'
down_revision = '20261212_0029'
branch_labels = None
depends_on = None


def _columns(table: str):
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _add(table: str, column) -> None:
    if table not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    if column.name in _columns(table):
        return
    if op.get_bind().dialect.name == 'sqlite':
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(column)
    else:
        op.add_column(table, column)


def _drop(table: str, name: str) -> None:
    if table not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    if name not in _columns(table):
        return
    if op.get_bind().dialect.name == 'sqlite':
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column(name)
    else:
        op.drop_column(table, name)


def upgrade() -> None:
    _add('saved_reports', sa.Column('next_run_at', sa.DateTime(), nullable=True, index=True))
    _add('report_runs', sa.Column('result_json', sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if 'saved_reports' in set(sa.inspect(bind).get_table_names()):
        indexes = {idx['name'] for idx in sa.inspect(bind).get_indexes('saved_reports')}
        if 'ix_saved_reports_next_run_at' in indexes:
            op.drop_index('ix_saved_reports_next_run_at', table_name='saved_reports')
    _drop('report_runs', 'result_json')
    _drop('saved_reports', 'next_run_at')
