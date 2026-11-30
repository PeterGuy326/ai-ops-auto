"""Record local edition exports independently from publisher jobs."""

from alembic import op
import sqlalchemy as sa

revision = "d07e36a4258f"
down_revision = "c6f18a27d504"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edition_exports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("article_id", sa.Integer(), sa.ForeignKey("articles.id"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("version", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table("edition_exports")
