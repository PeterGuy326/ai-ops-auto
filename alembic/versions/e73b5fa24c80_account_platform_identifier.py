"""Identify explicitly registered platform accounts across projects."""

from alembic import op
import sqlalchemy as sa

revision = "e73b5fa24c80"
down_revision = "d07e36a4258f"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("accounts", sa.Column("platform_identifier", sa.String(128), nullable=True))
    op.create_index("uq_accounts_platform_identifier", "accounts", ["platform", "platform_identifier"], unique=True)


def downgrade():
    op.drop_index("uq_accounts_platform_identifier", table_name="accounts")
    op.drop_column("accounts", "platform_identifier")
