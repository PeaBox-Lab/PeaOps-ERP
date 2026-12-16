"""Add the PeaWork HRMS finance bridge connection table.

Revision ID: 20261202_0010
Revises: 20261201_0009
"""
import sqlalchemy as sa

from alembic import op

revision = '20261202_0010'
down_revision = '20261201_0009'
branch_labels = None
depends_on = None

TABLE = 'peawork_connections'


def _account_fk(name: str) -> sa.ForeignKey:
    return sa.ForeignKey('accounts.id', ondelete='RESTRICT', name=f'fk_{TABLE}_{name}')


def upgrade() -> None:
    # The baseline migration uses Base.metadata.create_all(), so a fresh
    # database may already contain this table from the current model metadata.
    existing_tables = set(sa.inspect(op.get_bind()).get_table_names())
    if TABLE in existing_tables:
        if f'ix_{TABLE}_organization_id' not in {
            index['name'] for index in sa.inspect(op.get_bind()).get_indexes(TABLE)
        }:
            op.create_index(f'ix_{TABLE}_organization_id', TABLE, ['organization_id'])
        return
    op.create_table(
        TABLE,
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id', ondelete='RESTRICT',
                                                          name=f'fk_{TABLE}_company'), nullable=False),
        sa.Column('base_url', sa.String(255), nullable=False),
        sa.Column('organization_id', sa.String(80), nullable=False),
        sa.Column('credential_env', sa.String(120), nullable=False),
        sa.Column('salary_expense_account_id', sa.Integer(), _account_fk('salary_expense'), nullable=True),
        sa.Column('statutory_payable_account_id', sa.Integer(), _account_fk('statutory_payable'), nullable=True),
        sa.Column('employer_statutory_expense_account_id', sa.Integer(), _account_fk('employer_expense'), nullable=True),
        sa.Column('employer_statutory_payable_account_id', sa.Integer(), _account_fk('employer_payable'), nullable=True),
        sa.Column('salary_clearing_account_id', sa.Integer(), _account_fk('salary_clearing'), nullable=True),
        sa.Column('account_mappings_json', sa.Text(), nullable=False, server_default='{}'),
        sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('last_success_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('company_id', name=f'uq_{TABLE}_company'),
    )
    op.create_index(f'ix_{TABLE}_organization_id', TABLE, ['organization_id'])


def downgrade() -> None:
    bind = op.get_bind()
    existing_tables = set(sa.inspect(bind).get_table_names())
    if TABLE not in existing_tables:
        return
    if f'ix_{TABLE}_organization_id' in {index['name'] for index in sa.inspect(bind).get_indexes(TABLE)}:
        op.drop_index(f'ix_{TABLE}_organization_id', table_name=TABLE)
    op.drop_table(TABLE)
