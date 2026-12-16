"""Add company scope to audit_events.

Revision ID: 20261205_0025
Revises: 20261205_0024

Audit rows previously recorded neither the acting user (always the model
default ``system``) nor the tenant. The actor is now threaded from the
authenticated principal at every call site; this revision adds the
nullable ``company_id`` column those writes populate. Historical rows keep
NULL (their tenant cannot be inferred reliably from entity ids alone).
"""
import sqlalchemy as sa

from alembic import op

revision = '20261205_0025'
down_revision = '20261205_0024'
branch_labels = None
depends_on = None

TABLE = 'audit_events'


def _columns():
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}


def upgrade() -> None:
    if TABLE not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    if 'company_id' in _columns():
        return
    column = sa.Column('company_id', sa.Integer(),
                       sa.ForeignKey('companies.id', ondelete='SET NULL'),
                       nullable=True, index=True)
    if op.get_bind().dialect.name == 'sqlite':
        # Batch table recreation cannot re-add an unnamed FK reliably (same
        # pattern as 20261204_0022); the model declares the FK for fresh DBs.
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.add_column(sa.Column('company_id', sa.Integer(), nullable=True, index=True))
    else:
        op.add_column(TABLE, column)


def downgrade() -> None:
    if TABLE not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    if 'company_id' not in _columns():
        return
    bind = op.get_bind()
    indexes = {idx['name'] for idx in sa.inspect(bind).get_indexes(TABLE)}
    if 'ix_audit_events_company_id' in indexes:
        op.drop_index('ix_audit_events_company_id', table_name=TABLE)
    if bind.dialect.name == 'sqlite':
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.drop_column('company_id')
    else:
        op.drop_column(TABLE, 'company_id')
