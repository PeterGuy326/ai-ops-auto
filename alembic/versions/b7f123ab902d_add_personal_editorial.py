"""Store immutable writing voices and private editorial history."""

from alembic import op
import sqlalchemy as sa

revision = "b7f123ab902d"
down_revision = "e8b4c6d2a901"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "writing_voices",
        sa.Column("version", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("rules", sa.Text(), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "article_editorial",
        sa.Column("article_id", sa.Integer(), sa.ForeignKey("articles.id"), primary_key=True),
        sa.Column("record", sa.JSON(), nullable=False),
    )
    op.create_table(
        "publication_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("publish_jobs.id"), nullable=False),
        sa.Column("visibility", sa.String(32), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("post_id", sa.String(128)),
        sa.Column("url", sa.String(512)),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_publication_observations_job_id", "publication_observations", ["job_id"])


def downgrade():
    op.drop_table("publication_observations")
    op.drop_table("article_editorial")
    op.drop_table("writing_voices")
