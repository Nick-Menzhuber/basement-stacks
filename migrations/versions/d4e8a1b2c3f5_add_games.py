"""add games table for the board and card game shelf

Revision ID: d4e8a1b2c3f5
Revises: c7d2e9f1a3b4
Create Date: 2026-12-06 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd4e8a1b2c3f5'
down_revision = 'c7d2e9f1a3b4'
branch_labels = None
depends_on = None


def upgrade():
    # app.py's db.create_all() may already have made this table on deploy
    if sa.inspect(op.get_bind()).has_table('games'):
        return
    op.create_table(
        'games',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('bgg_id', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=300), nullable=False),
        sa.Column('year_published', sa.Integer(), nullable=True),
        sa.Column('publisher', sa.String(length=200), nullable=True),
        sa.Column('image_url', sa.String(length=500), nullable=True),
        sa.Column('custom_image_url', sa.String(length=500), nullable=True),
        sa.Column('min_players', sa.Integer(), nullable=True),
        sa.Column('max_players', sa.Integer(), nullable=True),
        sa.Column('min_playtime', sa.Integer(), nullable=True),
        sa.Column('max_playtime', sa.Integer(), nullable=True),
        sa.Column('hidden', sa.Boolean(), nullable=False),
        sa.Column('date_added', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('bgg_id')
    )


def downgrade():
    op.drop_table('games')
