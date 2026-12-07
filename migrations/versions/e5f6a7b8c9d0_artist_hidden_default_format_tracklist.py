"""artists.hidden defaults to false; cache each format's tracklist

Revision ID: e5f6a7b8c9d0
Revises: d4e8a1b2c3f5
Create Date: 2026-12-07 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5f6a7b8c9d0'
down_revision = 'd4e8a1b2c3f5'
branch_labels = None
depends_on = None


def upgrade():
    # Artists the sync created without a value were left NULL, which
    # "hidden == False" filters quietly treated as hidden
    op.execute('UPDATE artists SET hidden = false WHERE hidden IS NULL')
    with op.batch_alter_table('artists', schema=None) as batch_op:
        batch_op.alter_column('hidden', existing_type=sa.Boolean(),
                              nullable=False, server_default=sa.false())

    columns = [c['name'] for c in sa.inspect(op.get_bind()).get_columns('formats')]
    if 'tracklist' not in columns:
        with op.batch_alter_table('formats', schema=None) as batch_op:
            batch_op.add_column(sa.Column('tracklist', sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table('formats', schema=None) as batch_op:
        batch_op.drop_column('tracklist')
    with op.batch_alter_table('artists', schema=None) as batch_op:
        batch_op.alter_column('hidden', existing_type=sa.Boolean(),
                              nullable=True, server_default=None)
