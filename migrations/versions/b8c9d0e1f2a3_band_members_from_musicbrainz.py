"""band members from MusicBrainz: stints, your settings, match status

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-08 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'b8c9d0e1f2a3'
down_revision = 'a7b8c9d0e1f2'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made these
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('member_stints'):
        op.create_table(
            'member_stints',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('group_id', sa.Integer(), sa.ForeignKey('artists.id'), nullable=False),
            sa.Column('artist_id', sa.Integer(), sa.ForeignKey('artists.id'), nullable=False),
            sa.Column('begin_year', sa.Integer(), nullable=True),
            sa.Column('end_year', sa.Integer(), nullable=True),
        )
        op.create_index('ix_member_stints_group_id', 'member_stints', ['group_id'])
    if not inspector.has_table('member_settings'):
        op.create_table(
            'member_settings',
            sa.Column('group_id', sa.Integer(), sa.ForeignKey('artists.id'), primary_key=True),
            sa.Column('artist_id', sa.Integer(), sa.ForeignKey('artists.id'), primary_key=True),
            sa.Column('setting', sa.String(10), nullable=False),
        )
    if not inspector.has_table('musicbrainz_links'):
        op.create_table(
            'musicbrainz_links',
            sa.Column('artist_id', sa.Integer(), sa.ForeignKey('artists.id'), primary_key=True),
            sa.Column('status', sa.String(20), nullable=False),
            sa.Column('candidates', sa.Text(), nullable=True),
            sa.Column('members_source', sa.String(20), nullable=True),
            sa.Column('checked_at', sa.DateTime(), nullable=False),
            sa.Column('photo_checked_at', sa.DateTime(), nullable=True),
        )


def downgrade():
    op.drop_table('musicbrainz_links')
    op.drop_table('member_settings')
    op.drop_table('member_stints')
