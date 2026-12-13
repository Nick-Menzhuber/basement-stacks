"""movies and TV: titles, video_items, video_item_titles

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-12-13 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'e1f2a3b4c5d6'
down_revision = 'd0e1f2a3b4c5'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made these
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('titles'):
        op.create_table(
            'titles',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('tmdb_type', sa.String(5), nullable=False),
            sa.Column('tmdb_id', sa.Integer(), nullable=False),
            sa.Column('name', sa.String(300), nullable=False),
            sa.Column('sort_name', sa.String(300)),
            sa.Column('year', sa.Integer()),
            sa.Column('end_year', sa.Integer()),
            sa.Column('overview', sa.Text()),
            sa.Column('poster_path', sa.String(100)),
            sa.Column('backdrop_path', sa.String(100)),
            sa.Column('runtime', sa.Integer()),
            sa.Column('season_count', sa.Integer()),
            sa.Column('genres', sa.String(300)),
            sa.Column('people', sa.String(300)),
            sa.Column('certification', sa.String(20)),
            sa.Column('collection_id', sa.Integer()),
            sa.Column('collection_name', sa.String(300)),
            sa.Column('hidden', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('date_added', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime()),
            sa.UniqueConstraint('tmdb_type', 'tmdb_id'),
        )
    if not inspector.has_table('video_items'):
        op.create_table(
            'video_items',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('name', sa.String(300), nullable=False),
            sa.Column('format', sa.String(30)),
            sa.Column('upc', sa.String(14)),
            sa.Column('location', sa.String(200)),
            sa.Column('notes', sa.Text()),
            sa.Column('date_added', sa.DateTime(), nullable=False),
        )
        op.create_index('ix_video_items_upc', 'video_items', ['upc'])
    if not inspector.has_table('video_item_titles'):
        op.create_table(
            'video_item_titles',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('item_id', sa.Integer(), sa.ForeignKey('video_items.id', ondelete='CASCADE'), nullable=False),
            sa.Column('title_id', sa.Integer(), sa.ForeignKey('titles.id'), nullable=False),
            sa.Column('seasons', sa.String(200)),
            sa.Column('position', sa.Integer(), nullable=False, server_default='0'),
        )
        op.create_index('ix_video_item_titles_item_id', 'video_item_titles', ['item_id'])
        op.create_index('ix_video_item_titles_title_id', 'video_item_titles', ['title_id'])


def downgrade():
    op.drop_table('video_item_titles')
    op.drop_table('video_items')
    op.drop_table('titles')
