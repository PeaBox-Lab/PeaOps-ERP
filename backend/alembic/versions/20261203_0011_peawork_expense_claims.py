"""Add PeaWork expense-claim posting accounts to the finance bridge.

Revision ID: 20261203_0011
Revises: 20261202_0010
"""
import sqlalchemy as sa

from alembic import op

revision = '20261203_0011'
down_revision = '20261202_0010'
branch_labels = None
depends_on = None

TABLE = 'peawork_connections'

COLUMNS = {
    'expense_expense_account_id': sa.Column(
        'expense_expense_account_id', sa.Integer(),
        sa.ForeignKey('accounts.id', ondelete='RESTRICT',
                      name='fk_peawork_connections_expense_expense'), nullable=True),
    'expense_payable_account_id': sa.Column(
        'expense_payable_account_id', sa.Integer(),
        sa.ForeignKey('accounts.id', ondelete='RESTRICT',
                      name='fk_peawork_connections_expense_payable'), nullable=True),
    'expense_category_mappings_json': sa.Column(
        'expense_category_mappings_json', sa.Text(), nullable=False, server_default='{}'),
}


def _existing_columns():
    return {column['name'] for column in sa.inspect(op.get_bind()).get_columns(TABLE)}


def _alter(add: bool) -> None:
    existing = _existing_columns()
    pending = {
        name: column for name, column in COLUMNS.items()
        if ((name not in existing) if add else (name in existing))
    }
    if not pending:
        return
    bind = op.get_bind()
    if bind.dialect.name == 'sqlite':
        with op.batch_alter_table(TABLE) as batch_op:
            for name, column in pending.items():
                if add:
                    batch_op.add_column(column)
                else:
                    batch_op.drop_column(name)
        return
    for name, column in pending.items():
        if add:
            op.add_column(TABLE, column)
        else:
            op.drop_column(TABLE, name)


def upgrade() -> None:
    if TABLE not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    _alter(True)


def downgrade() -> None:
    if TABLE not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    _alter(False)
