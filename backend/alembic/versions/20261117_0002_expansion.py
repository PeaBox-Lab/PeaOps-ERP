
"""v0.8.2 expansion: MFA, notifications, attachments, bank recon, fixed assets, CRM, manufacturing, projects, maintenance, consolidation, treasury.

Revision ID: 20261117_0002
Revises: 20261116_0001
"""
import sqlalchemy as sa

from alembic import op
from app.core.db import Base
from app.domain import models  # noqa: F401 - registers every model on Base.metadata

revision='20261117_0002';down_revision='20261116_0001';branch_labels=None;depends_on=None

NEW_TABLES=['notifications','attachments','bank_reconciliations','fixed_assets','leads','opportunities','bill_of_materials','bill_of_material_lines','work_orders','projects','project_tasks','maintenance_assets','maintenance_work_orders','ledger_consolidations','treasury_accounts','smtp_settings']

# Live opportunities.stage_id FKs pipeline_stages, which migration _0022
# formally introduces. On PostgreSQL the FK target must exist before
# opportunities is created (SQLite tolerated the old order via the baseline
# create_all subversion), so create the prerequisite here too — _0022's
# guarded create then becomes a skip on fresh databases.
_PREREQUISITE_TABLES=['pipeline_stages']

def _ensure_columns(table, columns):
    bind=op.get_bind(); inspector=sa.inspect(bind)
    existing={c['name'] for c in inspector.get_columns(table)}
    for col in columns:
        if col['name'] not in existing:
            op.add_column(table, sa.Column(col['name'], col['type'], nullable=col.get('nullable',True), server_default=col.get('server_default')))

def _ensure_tables():
    bind=op.get_bind(); inspector=sa.inspect(bind)
    existing=set(inspector.get_table_names())
    wanted=set(NEW_TABLES)|set(_PREREQUISITE_TABLES)
    # Dependency order (FK targets first) — matters on PostgreSQL.
    for table in Base.metadata.sorted_tables:
        if table.name in wanted and table.name not in existing:
            table.create(bind)

def upgrade():
    _ensure_columns('users',[
        {'name':'mfa_secret','type':sa.String(64),'nullable':True},
        {'name':'mfa_enabled','type':sa.Boolean,'nullable':False,'server_default':sa.text('false')},
    ])
    _ensure_tables()

def downgrade():
    bind=op.get_bind(); inspector=sa.inspect(bind)
    existing=set(inspector.get_table_names())
    wanted=set(NEW_TABLES)|set(_PREREQUISITE_TABLES)
    for table in reversed(Base.metadata.sorted_tables):
        if table.name in wanted and table.name in existing:
            op.drop_table(table.name)
    cols={c['name'] for c in sa.inspect(bind).get_columns('users')}
    for name in ['mfa_enabled','mfa_secret']:
        if name in cols:
            op.drop_column('users',name)
