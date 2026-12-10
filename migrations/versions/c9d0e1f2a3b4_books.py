"""books

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-10 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'c9d0e1f2a3b4'
down_revision = 'b8c9d0e1f2a3'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made it
    if sa.inspect(op.get_bind()).has_table('books'):
        return
    op.create_table(
        'books',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('title', sa.String(500), nullable=False),
        sa.Column('subtitle', sa.String(500)),
        sa.Column('authors', sa.String(500)),
        sa.Column('author_sort', sa.String(300)),
        sa.Column('publisher', sa.String(300)),
        sa.Column('publish_year', sa.Integer()),
        sa.Column('first_published', sa.Integer()),
        sa.Column('pages', sa.Integer()),
        sa.Column('format', sa.String(50)),
        sa.Column('isbn13', sa.String(13)),
        sa.Column('isbn10', sa.String(10)),
        sa.Column('ol_work_id', sa.String(20)),
        sa.Column('ol_edition_id', sa.String(20)),
        sa.Column('google_id', sa.String(30)),
        sa.Column('description', sa.Text()),
        sa.Column('subjects', sa.String(1000)),
        sa.Column('condition', sa.String(30)),
        sa.Column('location', sa.String(200)),
        sa.Column('acquired', sa.String(300)),
        sa.Column('notes', sa.Text()),
        sa.Column('hidden', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('cover', sa.LargeBinary()),
        sa.Column('cover_thumb', sa.LargeBinary()),
        sa.Column('has_cover', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('cover_version', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('date_added', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_books_isbn13', 'books', ['isbn13'])
    op.create_index('ix_books_ol_work_id', 'books', ['ol_work_id'])


def downgrade():
    op.drop_table('books')
