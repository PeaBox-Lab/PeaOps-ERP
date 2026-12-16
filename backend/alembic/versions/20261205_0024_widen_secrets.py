"""Widen secret columns for encrypted-at-rest values.

Revision ID: 20261205_0024
Revises: 20261205_0023

Fernet tokens (with the ``enc:v1:`` prefix) are longer than the plaintext
secrets they replace, so ``users.mfa_secret`` (was 64) and
``smtp_settings.password`` (was 300) are widened. SQLite does not enforce
VARCHAR lengths, but PostgreSQL does.
"""
import sqlalchemy as sa

from alembic import op

revision = '20261205_0024'
down_revision = '20261205_0023'
branch_labels = None
depends_on = None

WIDEN = (
    ('users', 'mfa_secret', 64, 255),
    ('smtp_settings', 'password', 300, 1000),
)


def _alter(table: str, column: str, length: int) -> None:
    if table not in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    if op.get_bind().dialect.name == 'sqlite':
        with op.batch_alter_table(table) as batch_op:
            batch_op.alter_column(column, type_=sa.String(length))
    else:
        op.alter_column(table, column, type_=sa.String(length))


def upgrade() -> None:
    for table, column, _old_length, new_length in WIDEN:
        _alter(table, column, new_length)


def downgrade() -> None:
    for table, column, old_length, _new_length in WIDEN:
        _alter(table, column, old_length)
