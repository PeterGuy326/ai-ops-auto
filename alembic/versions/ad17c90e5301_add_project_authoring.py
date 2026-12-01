"""Project writing settings, reusable method templates and approved story angles."""

from alembic import op
import sqlalchemy as sa

revision = "ad17c90e5301"
down_revision = "f58a2c1d7e30"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "project_writing_profiles",
        sa.Column("topic_id", sa.Integer(), sa.ForeignKey("topics.id"), primary_key=True),
        sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
    )
    op.create_table(
        "writing_templates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False, unique=True),
        sa.Column("settings", sa.JSON(), nullable=False),
    )
    op.create_table(
        "candidate_angle_plans",
        sa.Column("topic_id", sa.Integer(), sa.ForeignKey("topics.id"), primary_key=True),
        sa.Column("candidate_id", sa.String(160), primary_key=True),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("article_id", sa.Integer(), sa.ForeignKey("articles.id"), nullable=True),
        sa.Column("selection_hash", sa.String(64), nullable=True),
    )


def downgrade():
    op.drop_table("candidate_angle_plans")
    op.drop_table("writing_templates")
    op.drop_table("project_writing_profiles")
