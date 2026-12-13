"""screensaver exclusions and staff picks

Revision ID: a3b4c5d6e7f8
Revises: f2a3b4c5d6e7
Create Date: 2026-12-13 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'a3b4c5d6e7f8'
down_revision = 'f2a3b4c5d6e7'
branch_labels = None
depends_on = None


def upgrade():
    # The app's create_all may already have made these
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('screensaver_exclusions'):
        op.create_table(
            'screensaver_exclusions',
            sa.Column('kind', sa.String(20), primary_key=True),
            sa.Column('item_id', sa.Integer(), primary_key=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
    if not inspector.has_table('staff_picks'):
        op.create_table(
            'staff_picks',
            sa.Column('kind', sa.String(20), primary_key=True),
            sa.Column('item_id', sa.Integer(), primary_key=True),
            sa.Column('picker', sa.String(40), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )


def downgrade():
    op.drop_table('staff_picks')
    op.drop_table('screensaver_exclusions')
