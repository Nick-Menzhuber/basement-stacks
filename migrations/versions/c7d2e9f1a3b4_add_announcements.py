"""add announcements and display_settings for the screensaver banner

Revision ID: c7d2e9f1a3b4
Revises: b3f1c2d4e5a6
Create Date: 2026-12-05 16:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c7d2e9f1a3b4'
down_revision = 'b3f1c2d4e5a6'
branch_labels = None
depends_on = None


def _has_table(name):
    # app.py's db.create_all() may already have made these on deploy
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade():
    if not _has_table('announcements'):
        op.create_table(
            'announcements',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('text', sa.String(length=300), nullable=False),
            sa.Column('active', sa.Boolean(), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id')
        )
    if not _has_table('display_settings'):
        op.create_table(
            'display_settings',
            sa.Column('key', sa.String(length=50), nullable=False),
            sa.Column('value', sa.String(length=500), nullable=True),
            sa.PrimaryKeyConstraint('key')
        )


def downgrade():
    op.drop_table('display_settings')
    op.drop_table('announcements')
