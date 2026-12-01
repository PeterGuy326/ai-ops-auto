"""Record the first confirmed creator connection for pilot reporting."""

import sqlalchemy as sa
from alembic import op

revision = "962e6bdb02c4"
down_revision = "81c2d4e6f801"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("creator_connections", sa.Column("first_connected_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("creator_connections", "first_connected_at")
