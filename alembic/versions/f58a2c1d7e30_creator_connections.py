"""Store project-scoped creator MCP connections."""

from alembic import op
import sqlalchemy as sa

revision = "f58a2c1d7e30"
down_revision = "e73b5fa24c80"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "creator_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("topic_id", sa.Integer(), sa.ForeignKey("topics.id"), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("token_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("permissions", sa.JSON(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_creator_connections_topic_id", "creator_connections", ["topic_id"])


def downgrade():
    op.drop_table("creator_connections")
