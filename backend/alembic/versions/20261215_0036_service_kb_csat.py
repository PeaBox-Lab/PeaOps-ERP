"""Service-desk knowledge base articles and CSAT ticket feedback.

Revision ID: 20261215_0036
Revises: 20261213_0035
"""
from alembic import op
import sqlalchemy as sa

revision = '20261215_0036'
down_revision = '20261213_0035'
branch_labels = None
depends_on = None


def _table_exists(name: str) -> bool:
    return name in {t for t in sa.inspect(op.get_bind()).get_table_names()}


def upgrade() -> None:
    if not _table_exists('knowledge_articles'):
        op.create_table(
            'knowledge_articles',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id'), nullable=False),
            sa.Column('title', sa.String(200), nullable=False),
            sa.Column('body', sa.Text(), nullable=False),
            sa.Column('category', sa.String(60), nullable=False, server_default='general'),
            sa.Column('status', sa.String(20), nullable=False, server_default='draft'),
            sa.Column('author', sa.String(120), nullable=False, server_default='system'),
            sa.Column('view_count', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_knowledge_articles_company_id', 'knowledge_articles', ['company_id'])
        op.create_index('ix_knowledge_articles_title', 'knowledge_articles', ['title'])
        op.create_index('ix_knowledge_articles_category', 'knowledge_articles', ['category'])
        op.create_index('ix_knowledge_articles_status', 'knowledge_articles', ['status'])

    if not _table_exists('ticket_feedback'):
        op.create_table(
            'ticket_feedback',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('company_id', sa.Integer(), sa.ForeignKey('companies.id'), nullable=False),
            sa.Column('ticket_id', sa.Integer(), sa.ForeignKey('service_tickets.id', ondelete='CASCADE'), nullable=False),
            sa.Column('rating', sa.Integer(), nullable=False),
            sa.Column('comment', sa.Text(), nullable=False, server_default=''),
            sa.Column('created_by', sa.String(120), nullable=False, server_default='system'),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('ticket_id', name='uq_ticket_feedback_ticket'),
        )
        op.create_index('ix_ticket_feedback_company_id', 'ticket_feedback', ['company_id'])
        op.create_index('ix_ticket_feedback_ticket_id', 'ticket_feedback', ['ticket_id'])


def downgrade() -> None:
    if _table_exists('ticket_feedback'):
        op.drop_table('ticket_feedback')
    if _table_exists('knowledge_articles'):
        op.drop_table('knowledge_articles')
