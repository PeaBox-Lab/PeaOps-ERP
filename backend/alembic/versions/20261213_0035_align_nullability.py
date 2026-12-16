"""Align nullability of journal_entries.posting_date and tasks text columns.

Revision ID: 20261213_0035
Revises: 20261213_0034

The frozen-baseline fresh chain creates journal_entries via _0009 and tasks
via _0022, whose explicit create_table definitions left three columns
nullable where the live models have them NOT NULL. Guarded by inspector
state, so databases built by the old create_all baseline (already NOT NULL)
skip these alters entirely.
"""
from sqlalchemy import inspect

from alembic import op

revision = '20261213_0035'
down_revision = '20261213_0034'
branch_labels = None
depends_on = None

_TARGETS = (
    ('journal_entries', 'posting_date'),
    ('tasks', 'description'),
    ('tasks', 'assigned_to'),
)


def _set_nullable(table: str, column: str, nullable: bool) -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if table not in inspector.get_table_names():
        return
    cols = {c['name']: c for c in inspector.get_columns(table)}
    col = cols.get(column)
    if col is None or col['nullable'] == nullable:
        return
    if bind.dialect.name == 'sqlite':
        with op.batch_alter_table(table) as batch_op:
            batch_op.alter_column(column, nullable=nullable)
    else:
        op.alter_column(table, column, nullable=nullable)


def upgrade() -> None:
    for table, column in _TARGETS:
        _set_nullable(table, column, False)


def downgrade() -> None:
    for table, column in _TARGETS:
        _set_nullable(table, column, True)
