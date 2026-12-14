"""watch log: watches, watchlist and TV seasons

Revision ID: d6e7f8a9b0c1
Revises: c5d6e7f8a9b0
Create Date: 2026-12-14 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'd6e7f8a9b0c1'
down_revision = 'c5d6e7f8a9b0'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made these
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('watches'):
        op.create_table(
            'watches',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('title_id', sa.Integer(), sa.ForeignKey('titles.id', ondelete='CASCADE'), nullable=False),
            sa.Column('viewer', sa.String(40), nullable=True),
            sa.Column('season', sa.Integer(), nullable=True),
            sa.Column('episode', sa.Integer(), nullable=True),
            sa.Column('watched_at', sa.DateTime(), nullable=True),
            sa.Column('source', sa.String(10), nullable=False, server_default='manual'),
            sa.Column('trakt_id', sa.BigInteger(), nullable=True, unique=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
        op.create_index('ix_watches_title_id', 'watches', ['title_id'])
        op.create_index('ix_watches_viewer', 'watches', ['viewer'])
        op.create_index('ix_watches_watched_at', 'watches', ['watched_at'])
    if not inspector.has_table('watchlist'):
        op.create_table(
            'watchlist',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('title_id', sa.Integer(), sa.ForeignKey('titles.id', ondelete='CASCADE'), nullable=False),
            sa.Column('viewer', sa.String(40), nullable=True),
            sa.Column('added_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('title_id', 'viewer'),
        )
        op.create_index('ix_watchlist_title_id', 'watchlist', ['title_id'])
    if not inspector.has_table('tv_seasons'):
        op.create_table(
            'tv_seasons',
            sa.Column('title_id', sa.Integer(), sa.ForeignKey('titles.id', ondelete='CASCADE'), primary_key=True),
            sa.Column('season', sa.Integer(), primary_key=True),
            sa.Column('name', sa.String(200), nullable=True),
            sa.Column('episode_count', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('air_date', sa.Date(), nullable=True),
        )


def downgrade():
    op.drop_table('tv_seasons')
    op.drop_table('watchlist')
    op.drop_table('watches')
