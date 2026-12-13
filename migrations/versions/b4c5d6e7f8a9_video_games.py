"""video games: the Arcade

Revision ID: b4c5d6e7f8a9
Revises: a3b4c5d6e7f8
Create Date: 2026-12-13 23:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'b4c5d6e7f8a9'
down_revision = 'a3b4c5d6e7f8'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made these
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('video_games'):
        op.create_table(
            'video_games',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('igdb_id', sa.Integer(), nullable=False, unique=True),
            sa.Column('slug', sa.String(300)),
            sa.Column('name', sa.String(300), nullable=False),
            sa.Column('sort_name', sa.String(300)),
            sa.Column('year', sa.Integer()),
            sa.Column('summary', sa.Text()),
            sa.Column('cover_image_id', sa.String(50)),
            sa.Column('genres', sa.String(300)),
            sa.Column('developer', sa.String(300)),
            sa.Column('publisher', sa.String(300)),
            sa.Column('franchise', sa.String(300)),
            sa.Column('max_players', sa.Integer()),
            sa.Column('hidden', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('date_added', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime()),
        )
    if not inspector.has_table('video_game_copies'):
        op.create_table(
            'video_game_copies',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('game_id', sa.Integer(), sa.ForeignKey('video_games.id', ondelete='CASCADE'), nullable=False),
            sa.Column('platform_id', sa.Integer(), nullable=False),
            sa.Column('digital', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('upc', sa.String(14)),
            sa.Column('location', sa.String(200)),
            sa.Column('notes', sa.Text()),
            sa.Column('date_added', sa.DateTime(), nullable=False),
        )
        op.create_index('ix_video_game_copies_game_id', 'video_game_copies', ['game_id'])
        op.create_index('ix_video_game_copies_upc', 'video_game_copies', ['upc'])


def downgrade():
    op.drop_table('video_game_copies')
    op.drop_table('video_games')
