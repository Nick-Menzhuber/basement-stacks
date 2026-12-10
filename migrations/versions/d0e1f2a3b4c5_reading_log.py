"""reading log: owned / want_to_read on books, and book_readings

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-12-10 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'd0e1f2a3b4c5'
down_revision = 'c9d0e1f2a3b4'
branch_labels = None
depends_on = None


def upgrade():
    # The app adds these itself on startup (books.ensure_columns, create_all)
    inspector = sa.inspect(op.get_bind())
    columns = {c['name'] for c in inspector.get_columns('books')}
    if 'owned' not in columns:
        op.add_column('books', sa.Column('owned', sa.Boolean(), nullable=False, server_default=sa.true()))
    if 'want_to_read' not in columns:
        op.add_column('books', sa.Column('want_to_read', sa.Boolean(), nullable=False, server_default=sa.false()))
    if not inspector.has_table('book_readings'):
        op.create_table(
            'book_readings',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('book_id', sa.Integer(), sa.ForeignKey('books.id', ondelete='CASCADE'), nullable=False),
            sa.Column('started', sa.Date()),
            sa.Column('finished', sa.Date()),
            sa.Column('abandoned', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('rating', sa.SmallInteger()),
            sa.Column('notes', sa.Text()),
        )
        op.create_index('ix_book_readings_book_id', 'book_readings', ['book_id'])


def downgrade():
    op.drop_table('book_readings')
    op.drop_column('books', 'want_to_read')
    op.drop_column('books', 'owned')
