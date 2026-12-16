"""Reconcile schema gaps exposed by the frozen baseline (2026-12-13).

Revision ID: 20261213_0034
Revises: 20261212_0033

The 0001 baseline historically create_all()ed the *live* models, so four
tables (approval_records, auth_sessions, landed_costs, tenants), the
saved_reports.schedule_cron column and a set of list-page indexes were
never created by any migration — they only existed via that subversion.
With 0001 frozen to the v0.8.0 snapshot, a fresh database now follows the
migration chain alone, so this migration creates exactly those missing
objects. Everything is guarded by existence checks: on databases built by
the old baseline (all objects present) this is a no-op.
"""
from sqlalchemy import inspect

from alembic import op

revision = '20261213_0034'
down_revision = '20261212_0033'
branch_labels = None
depends_on = None

_MISSING_TABLES = ('approval_records', 'auth_sessions', 'landed_costs', 'tenants')


def upgrade():
    from app.domain import models as live

    bind = op.get_bind()
    inspector = inspect(bind)

    # 1) Missing tables (full current definitions; checkfirst skips existing).
    for name in _MISSING_TABLES:
        if name not in inspector.get_table_names():
            live.Base.metadata.tables[name].create(bind=bind, checkfirst=True)

    # 2) Missing column(s).
    if 'saved_reports' in inspector.get_table_names():
        cols = {c['name'] for c in inspector.get_columns('saved_reports')}
        if 'schedule_cron' not in cols:
            op.add_column('saved_reports', live.SavedReport.__table__.c.schedule_cron.copy())

    # 3) Missing indexes declared via index=True / named Index in models.
    existing_tables = set(inspector.get_table_names())
    for table in live.Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        existing_idx = {ix['name'] for ix in inspector.get_indexes(table.name)}
        for index in table.indexes:
            if index.name and index.name not in existing_idx:
                op.create_index(index.name, table.name, [c.name for c in index.columns],
                                unique=index.unique)


def downgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if 'saved_reports' in inspector.get_table_names():
        cols = {c['name'] for c in inspector.get_columns('saved_reports')}
        if 'schedule_cron' in cols:
            with op.batch_alter_table('saved_reports') as batch:
                batch.drop_column('schedule_cron')
    for name in reversed(_MISSING_TABLES):
        if name in inspector.get_table_names():
            op.drop_table(name)
