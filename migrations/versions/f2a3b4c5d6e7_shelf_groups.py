"""shelf groups: custom franchise order and merged franchises

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-12-13 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'f2a3b4c5d6e7'
down_revision = 'e1f2a3b4c5d6'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made these
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('shelf_groups'):
        op.create_table(
            'shelf_groups',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('name', sa.String(200), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
    if not inspector.has_table('shelf_group_collections'):
        op.create_table(
            'shelf_group_collections',
            sa.Column('collection_id', sa.Integer(), primary_key=True),
            sa.Column('group_id', sa.Integer(), sa.ForeignKey('shelf_groups.id', ondelete='CASCADE'), nullable=False),
            sa.Column('collection_name', sa.String(300)),
        )
        op.create_index('ix_shelf_group_collections_group_id', 'shelf_group_collections', ['group_id'])
    if not inspector.has_table('shelf_group_titles'):
        op.create_table(
            'shelf_group_titles',
            sa.Column('title_id', sa.Integer(), sa.ForeignKey('titles.id', ondelete='CASCADE'), primary_key=True),
            sa.Column('group_id', sa.Integer(), sa.ForeignKey('shelf_groups.id', ondelete='CASCADE'), nullable=False),
            sa.Column('position', sa.Integer(), nullable=False, server_default='0'),
        )
        op.create_index('ix_shelf_group_titles_group_id', 'shelf_group_titles', ['group_id'])


def downgrade():
    op.drop_table('shelf_group_titles')
    op.drop_table('shelf_group_collections')
    op.drop_table('shelf_groups')
