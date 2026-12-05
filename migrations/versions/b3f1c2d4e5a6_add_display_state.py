"""add display_state table for the bar TV

Revision ID: b3f1c2d4e5a6
Revises: 88abb6a0dcc8
Create Date: 2026-12-05 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b3f1c2d4e5a6'
down_revision = '88abb6a0dcc8'
branch_labels = None
depends_on = None


def upgrade():
    # app.py's db.create_all() may already have made this table on deploy
    if sa.inspect(op.get_bind()).has_table('display_state'):
        return
    op.create_table(
        'display_state',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('mode', sa.String(length=50), nullable=False),
        sa.Column('payload', sa.Text(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )


def downgrade():
    op.drop_table('display_state')
