"""Paragraph suggestions and optimistic writes shared by web and MCP editors."""

from collections import Counter
from datetime import UTC, datetime
from difflib import unified_diff
import re

from sqlalchemy import select, update

from ..core.enums import ArticleStatus, ContentType
from ..core.models import Article, ArticleEditorial
from ..core.time import as_utc_naive

FACT_PATTERN = re.compile(
    r'https?://[^\s)\]<>，。]+|“[^”\n]+”|「[^」\n]+」|『[^』\n]+』|"[^"\n]+"|[+-]?\d+(?:[.,]\d+)*(?:[%％])?'
)
_SEPARATOR = re.compile(r"(\r?\n[ \t]*\r?\n(?:[ \t]*\r?\n)*)")


class RevisionConflict(ValueError):
    pass


def drafts_in(topic_id):
    editions = select(ArticleEditorial.article_id).where(
        ArticleEditorial.record["parent"]["id"].as_integer().is_not(None)
    )
    return select(Article).where(
        Article.topic_id == topic_id,
        Article.status == ArticleStatus.DRAFT,
        Article.content_type.in_((ContentType.LONG_ARTICLE, ContentType.IMAGE_TEXT)),
        Article.extra["platform_archive"].as_string().is_(None),
        Article.id.not_in(editions),
    )


def check_facts(original, edited):
    if Counter(FACT_PATTERN.findall(original)) != Counter(FACT_PATTERN.findall(edited)):
        raise ValueError("生成稿的数字、引文或链接与原稿有差异，请重新生成或手动编辑原稿")


def numbered_paragraphs(body):
    return {i: p for i, p in enumerate(_SEPARATOR.split(body)[::2], start=1) if p.strip()}


def make_proposal(art, changes, voice, *, author=None):
    parts = _SEPARATOR.split(art.body)
    paragraphs = numbered_paragraphs(art.body)
    seen = set()
    for edit in changes:
        if edit.paragraph not in paragraphs or edit.paragraph in seen:
            raise ValueError("无效或重复的段落编号")
        seen.add(edit.paragraph)
        check_facts(paragraphs[edit.paragraph], edit.replacement)
        parts[(edit.paragraph - 1) * 2] = edit.replacement
    body = "".join(parts)
    result = {
        "source": {"title": art.title, "body": art.body},
        "body": body,
        "voice": voice,
        "diff": list(unified_diff(art.body.splitlines(), body.splitlines(), lineterm="")),
    }
    if author:
        result["author"] = author
    return result


def persist_editorial(db, art, revision, state, **fields):
    changed = db.execute(
        update(Article)
        .where(
            Article.id == art.id,
            Article.topic_id == art.topic_id,
            Article.updated_at == as_utc_naive(revision),
            Article.status == ArticleStatus.DRAFT,
        )
        .values(updated_at=datetime.now(UTC).replace(tzinfo=None), **fields)
    )
    if changed.rowcount != 1:
        raise RevisionConflict("稿件已更新，请重新读取")
    db.merge(ArticleEditorial(article_id=art.id, record=state))
    db.flush()
    db.refresh(art)
