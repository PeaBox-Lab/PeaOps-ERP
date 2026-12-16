"""Add the Phase 1 finance core: currencies, FX rates, budgets, bank statement
lines, credit/debit notes and GL linkage columns on existing documents.

Revision ID: 20261201_0009
Revises: 20261130_0008
"""
import sqlalchemy as sa

from alembic import op

revision = '20261201_0009'
down_revision = '20261130_0008'
branch_labels = None
depends_on = None

NEW_TABLES = (
    'credit_debit_notes', 'bank_statement_lines', 'budgets', 'exchange_rates', 'currencies',
)


_FK_COUNTERS = {}


def _fk(table: str):
    """Stable, explicitly named FKs are required by SQLite batch operations."""
    _FK_COUNTERS[table] = _FK_COUNTERS.get(table, 0) + 1
    return sa.ForeignKey(f'{table}.id', ondelete='RESTRICT',
                         name=f'fk_{table}_{_FK_COUNTERS[table]}')


def _add_columns(table: str, columns: dict) -> None:
    bind = op.get_bind()
    existing = {column['name'] for column in sa.inspect(bind).get_columns(table)}
    if bind.dialect.name == 'sqlite':
        # Batch mode lets SQLite add FK-bearing columns by recreating the table.
        with op.batch_alter_table(table) as batch_op:
            for name, column in columns.items():
                if name not in existing:
                    batch_op.add_column(column)
        return
    for name, column in columns.items():
        if name not in existing:
            op.add_column(table, column)


def upgrade():
    bind = op.get_bind()
    existing_tables = set(sa.inspect(bind).get_table_names())

    _add_columns('journal_entries', {
        'source_type': sa.Column('source_type', sa.String(50), nullable=True),
        'source_id': sa.Column('source_id', sa.String(80), nullable=True),
        'reversal_of_id': sa.Column('reversal_of_id', sa.Integer(), _fk('journal_entries'), nullable=True),
    })
    existing_indexes = {index['name'] for index in sa.inspect(bind).get_indexes('journal_entries')}
    for name, columns in (
        ('ix_journal_entries_source_type', ['source_type']),
        ('ix_journal_entries_source_id', ['source_id']),
        ('uq_journal_entries_source', ['company_id', 'source_type', 'source_id']),
    ):
        if name not in existing_indexes:
            op.create_index(name, 'journal_entries', columns,
                            unique=name == 'uq_journal_entries_source')
    _add_columns('invoices', {
        'exchange_rate': sa.Column('exchange_rate', sa.Numeric(18, 6), nullable=False,
                                   server_default=sa.text('1')),
    })
    _add_columns('payments', {
        'exchange_rate': sa.Column('exchange_rate', sa.Numeric(18, 6), nullable=False,
                                   server_default=sa.text('1')),
    })
    _add_columns('posting_profiles', {
        'asset_account_id': sa.Column('asset_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'accumulated_depreciation_account_id': sa.Column('accumulated_depreciation_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'depreciation_expense_account_id': sa.Column('depreciation_expense_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'sales_returns_account_id': sa.Column('sales_returns_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'clearing_account_id': sa.Column('clearing_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'fx_gain_account_id': sa.Column('fx_gain_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'fx_loss_account_id': sa.Column('fx_loss_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'bank_fee_account_id': sa.Column('bank_fee_account_id', sa.Integer(), _fk('accounts'), nullable=True),
    })
    _add_columns('fixed_assets', {
        'asset_account_id': sa.Column('asset_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'accumulated_depreciation_account_id': sa.Column('accumulated_depreciation_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'depreciation_expense_account_id': sa.Column('depreciation_expense_account_id', sa.Integer(), _fk('accounts'), nullable=True),
        'impairment_loss': sa.Column('impairment_loss', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0')),
        'disposal_date': sa.Column('disposal_date', sa.Date(), nullable=True),
        'disposal_proceeds': sa.Column('disposal_proceeds', sa.Numeric(18, 2), nullable=False, server_default=sa.text('0')),
        'disposal_journal_id': sa.Column('disposal_journal_id', sa.Integer(), _fk('journal_entries'), nullable=True),
    })

    if 'currencies' not in existing_tables:
        op.create_table(
            'currencies',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _fk('companies'), nullable=False),
            sa.Column('code', sa.String(3), nullable=False),
            sa.Column('name', sa.String(80), nullable=False),
            sa.Column('symbol', sa.String(10), nullable=False, server_default=sa.text("''")),
            sa.Column('decimal_places', sa.Integer(), nullable=False, server_default=sa.text('2')),
            sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.UniqueConstraint('company_id', 'code', name='uq_currency_company_code'),
        )
        op.create_index('ix_currencies_company_id', 'currencies', ['company_id'])
        op.create_index('ix_currencies_code', 'currencies', ['code'])

    if 'exchange_rates' not in existing_tables:
        op.create_table(
            'exchange_rates',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _fk('companies'), nullable=False),
            sa.Column('from_currency', sa.String(3), nullable=False),
            sa.Column('to_currency', sa.String(3), nullable=False),
            sa.Column('rate', sa.Numeric(18, 6), nullable=False),
            sa.Column('effective_date', sa.Date(), nullable=False),
            sa.Column('source', sa.String(80), nullable=False, server_default=sa.text("'manual'")),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'from_currency', 'to_currency', 'effective_date',
                                name='uq_exchange_rate_company_pair_date'),
        )
        op.create_index('ix_exchange_rates_company_id', 'exchange_rates', ['company_id'])
        op.create_index('ix_exchange_rates_from_currency', 'exchange_rates', ['from_currency'])
        op.create_index('ix_exchange_rates_to_currency', 'exchange_rates', ['to_currency'])
        op.create_index('ix_exchange_rates_effective_date', 'exchange_rates', ['effective_date'])

    if 'budgets' not in existing_tables:
        op.create_table(
            'budgets',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _fk('companies'), nullable=False),
            sa.Column('name', sa.String(120), nullable=False),
            sa.Column('account_id', sa.Integer(), _fk('accounts'), nullable=False),
            sa.Column('cost_center', sa.String(60), nullable=False, server_default=sa.text("''")),
            sa.Column('period_start', sa.Date(), nullable=False),
            sa.Column('period_end', sa.Date(), nullable=False),
            sa.Column('amount', sa.Numeric(18, 2), nullable=False),
            sa.Column('alert_threshold', sa.Integer(), nullable=False, server_default=sa.text('80')),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'active'")),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'name', 'account_id', 'period_start',
                                name='uq_budget_company_name_account_period'),
        )
        op.create_index('ix_budgets_company_id', 'budgets', ['company_id'])
        op.create_index('ix_budgets_account_id', 'budgets', ['account_id'])

    if 'bank_statement_lines' not in existing_tables:
        op.create_table(
            'bank_statement_lines',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _fk('companies'), nullable=False),
            sa.Column('bank_account_id', sa.Integer(), _fk('bank_accounts'), nullable=False),
            sa.Column('reconciliation_id', sa.Integer(), _fk('bank_reconciliations'), nullable=True),
            sa.Column('statement_date', sa.Date(), nullable=False),
            sa.Column('description', sa.String(240), nullable=False),
            sa.Column('reference', sa.String(80), nullable=False, server_default=sa.text("''")),
            sa.Column('amount', sa.Numeric(18, 2), nullable=False),
            sa.Column('direction', sa.String(10), nullable=False, server_default=sa.text("'credit'")),
            sa.Column('currency', sa.String(3), nullable=False, server_default=sa.text("'INR'")),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'unmatched'")),
            sa.Column('matched_journal_id', sa.Integer(), _fk('journal_entries'), nullable=True),
            sa.Column('matched_at', sa.DateTime(), nullable=True),
            sa.Column('confidence', sa.Integer(), nullable=False, server_default=sa.text('0')),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_bank_statement_lines_company_id', 'bank_statement_lines', ['company_id'])
        op.create_index('ix_bank_statement_lines_bank_account_id', 'bank_statement_lines', ['bank_account_id'])
        op.create_index('ix_bank_statement_lines_reconciliation_id', 'bank_statement_lines', ['reconciliation_id'])
        op.create_index('ix_bank_statement_lines_statement_date', 'bank_statement_lines', ['statement_date'])
        op.create_index('ix_bank_statement_lines_status', 'bank_statement_lines', ['status'])

    if 'credit_debit_notes' not in existing_tables:
        op.create_table(
            'credit_debit_notes',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), _fk('companies'), nullable=False),
            sa.Column('source_invoice_id', sa.Integer(), _fk('invoices'), nullable=True),
            sa.Column('note_type', sa.String(10), nullable=False),
            sa.Column('number', sa.String(40), nullable=False),
            sa.Column('note_date', sa.Date(), nullable=False),
            sa.Column('amount', sa.Numeric(18, 2), nullable=False),
            sa.Column('reason', sa.Text(), nullable=False, server_default=sa.text("''")),
            sa.Column('status', sa.String(20), nullable=False, server_default=sa.text("'draft'")),
            sa.Column('journal_entry_id', sa.Integer(), _fk('journal_entries'), nullable=True),
            sa.Column('reversal_journal_id', sa.Integer(), _fk('journal_entries'), nullable=True),
            sa.Column('reversed_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('company_id', 'number', name='uq_credit_debit_note_company_number'),
        )
        op.create_index('ix_credit_debit_notes_company_id', 'credit_debit_notes', ['company_id'])
        op.create_index('ix_credit_debit_notes_source_invoice_id', 'credit_debit_notes', ['source_invoice_id'])
        op.create_index('ix_credit_debit_notes_note_type', 'credit_debit_notes', ['note_type'])
        op.create_index('ix_credit_debit_notes_number', 'credit_debit_notes', ['number'])


def downgrade():
    bind = op.get_bind()
    existing_tables = set(sa.inspect(bind).get_table_names())
    for table in NEW_TABLES:
        if table in existing_tables:
            op.drop_table(table)

    journal_indexes = {index['name'] for index in sa.inspect(bind).get_indexes('journal_entries')}
    for name in ('ix_journal_entries_source_type', 'ix_journal_entries_source_id', 'uq_journal_entries_source'):
        if name in journal_indexes:
            op.drop_index(name, table_name='journal_entries')

    def _drop_columns(table: str, names: list[str]) -> None:
        columns = {column['name'] for column in sa.inspect(bind).get_columns(table)}
        present = [name for name in names if name in columns]
        if not present:
            return
        if bind.dialect.name == 'sqlite':
            # SQLite cannot drop a column that is referenced by a foreign key
            # in place; batch mode recreates the table without those columns.
            recreate = []
            for index in sa.inspect(bind).get_indexes(table):
                columns = list(index.get('column_names') or index.get('columns') or [])
                if not set(columns) & set(present):
                    continue
                op.drop_index(index['name'], table_name=table)
                remaining = [column for column in columns if column not in present]
                if remaining:
                    recreate.append((index, remaining))
            with op.batch_alter_table(table) as batch_op:
                for name in present:
                    batch_op.drop_column(name)
            for index, remaining in recreate:
                op.create_index(index['name'], table, remaining, unique=bool(index.get('unique')))
        else:
            for name in present:
                op.drop_column(table, name)

    _drop_columns('fixed_assets', ['disposal_journal_id', 'disposal_proceeds', 'disposal_date',
                                   'impairment_loss', 'depreciation_expense_account_id',
                                   'accumulated_depreciation_account_id', 'asset_account_id'])
    _drop_columns('posting_profiles', ['bank_fee_account_id', 'fx_loss_account_id', 'fx_gain_account_id',
                                       'clearing_account_id', 'sales_returns_account_id',
                                       'depreciation_expense_account_id', 'accumulated_depreciation_account_id',
                                       'asset_account_id'])
    _drop_columns('payments', ['exchange_rate'])
    _drop_columns('invoices', ['exchange_rate'])
    _drop_columns('journal_entries', ['source_id', 'source_type', 'reversal_of_id'])
