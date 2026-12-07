"""release credits for releases with more than one artist

Revision ID: f1a2b3c4d5e6
Revises: e5f6a7b8c9d0
Create Date: 2026-12-07 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'f1a2b3c4d5e6'
down_revision = 'e5f6a7b8c9d0'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made it
    if sa.inspect(op.get_bind()).has_table('release_credits'):
        return
    op.create_table(
        'release_credits',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('release_id', sa.Integer(), sa.ForeignKey('releases.id'), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(300), nullable=False),
        sa.Column('discogs_artist_id', sa.String(50), nullable=True),
        sa.Column('join_text', sa.String(50), nullable=True),
    )
    op.create_index('ix_release_credits_release_id', 'release_credits', ['release_id'])
    op.create_index('ix_release_credits_discogs_artist_id', 'release_credits', ['discogs_artist_id'])


def downgrade():
    op.drop_table('release_credits')
