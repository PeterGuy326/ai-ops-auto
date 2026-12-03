"""Keep unavailable platform engagement counters distinct from observed zero."""

from alembic import op
import sqlalchemy as sa

revision = "92c3e5f709ab"
down_revision = "962e6bdb02c4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tiktok_inbox_transfers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("article_id", sa.Integer(), sa.ForeignKey("articles.id"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("transfer_id", sa.String(192)),
        sa.UniqueConstraint("article_id", "account_id", "sha256", name="uq_tiktok_inbox_delivery"),
    )
    with op.batch_alter_table("metrics") as batch:
        batch.add_column(sa.Column("creator_observation_key", sa.String(64)))
        batch.create_unique_constraint(
            "uq_metrics_creator_observation", ["creator_observation_key"]
        )
        for field in ("likes", "comments", "shares"):
            batch.alter_column(field, existing_type=sa.Integer(), nullable=True)


def downgrade():
    missing = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT COUNT(*) FROM metrics WHERE likes IS NULL OR comments IS NULL OR shares IS NULL"
            )
        )
        .scalar_one()
    )
    if missing:
        raise RuntimeError("Older schemas cannot represent the saved partial platform observations")
    op.drop_table("tiktok_inbox_transfers")
    with op.batch_alter_table("metrics") as batch:
        batch.drop_constraint("uq_metrics_creator_observation", type_="unique")
        batch.drop_column("creator_observation_key")
        for field in ("likes", "comments", "shares"):
            batch.alter_column(field, existing_type=sa.Integer(), nullable=False)
