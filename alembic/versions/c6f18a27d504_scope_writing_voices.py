"""Keep legacy voice versions available for explicit project assignment."""

from alembic import op
import sqlalchemy as sa

revision = "c6f18a27d504"
down_revision = "b7f123ab902d"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("writing_voices") as batch:
        batch.add_column(sa.Column("topic_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_voice_topic", "topics", ["topic_id"], ["id"])

    # A saved revision is stronger evidence than an article or account name.
    connection = op.get_bind()
    articles = sa.table("articles", sa.column("id"), sa.column("topic_id"))
    editorial = sa.table("article_editorial", sa.column("article_id"), sa.column("record", sa.JSON))
    voices = sa.table("writing_voices", sa.column("version"), sa.column("topic_id"))
    owners = {}
    for topic, state in connection.execute(
        sa.select(articles.c.topic_id, editorial.c.record).join_from(
            editorial, articles, articles.c.id == editorial.c.article_id
        )
    ):
        revisions = list((state.get("revisions") or {}).values())
        for item in [*revisions, state.get("proposal"), state.get("parent")]:
            if item and item.get("voice"):
                owners.setdefault(item["voice"], set()).add(topic)
    for version, topics in owners.items():
        if len(topics) == 1:
            connection.execute(voices.update().where(voices.c.version == version).values(topic_id=next(iter(topics))))


def downgrade():
    with op.batch_alter_table("writing_voices") as batch:
        batch.drop_constraint("fk_voice_topic", type_="foreignkey")
        batch.drop_column("topic_id")
