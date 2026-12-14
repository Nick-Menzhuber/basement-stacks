"""game groups: series shelved together in the Arcade

Revision ID: c5d6e7f8a9b0
Revises: b4c5d6e7f8a9
Create Date: 2026-12-14 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'c5d6e7f8a9b0'
down_revision = 'b4c5d6e7f8a9'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made these
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('game_groups'):
        op.create_table(
            'game_groups',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('name', sa.String(200), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
    if not inspector.has_table('game_group_members'):
        op.create_table(
            'game_group_members',
            sa.Column('game_id', sa.Integer(), sa.ForeignKey('video_games.id', ondelete='CASCADE'), primary_key=True),
            sa.Column('group_id', sa.Integer(), sa.ForeignKey('game_groups.id', ondelete='CASCADE'), nullable=False),
            sa.Column('position', sa.Integer(), nullable=False, server_default='0'),
        )
        op.create_index('ix_game_group_members_group_id', 'game_group_members', ['group_id'])


def downgrade():
    op.drop_table('game_group_members')
    op.drop_table('game_groups')
