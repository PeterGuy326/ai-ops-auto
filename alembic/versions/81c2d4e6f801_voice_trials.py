"""Keep anonymous writing trials and editorial decisions scoped to each project."""

from alembic import op
import sqlalchemy as sa

revision = "81c2d4e6f801"
down_revision = "ad17c90e5301"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "writing_voice_trials",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("topic_id", sa.Integer, sa.ForeignKey("topics.id"), nullable=False),
        sa.Column("variants", sa.JSON, nullable=False),
        sa.Column("choice", sa.String(8)),
    )
    op.create_table(
        "dismissed_voice_rules",
        sa.Column("topic_id", sa.Integer, sa.ForeignKey("topics.id"), primary_key=True),
        sa.Column("rule_id", sa.String(64), primary_key=True),
    )


def downgrade():
    op.drop_table("dismissed_voice_rules")
    op.drop_table("writing_voice_trials")
