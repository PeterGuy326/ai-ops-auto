"""Project series targets and publication history shared by selection and the workbench."""

import re
import unicodedata
from collections import defaultdict
from urllib.parse import parse_qsl, urlencode, urlsplit

from sqlalchemy import select

from ..core.enums import ArticleStatus, JobStatus
from ..core.models import Article, ArticleEditorial, PublishJob
from .editorial_line import read_line

SERIES_IDS = frozenset({"ai-practice", "open-source", "ai-basketball", "workplace", "news"})


def targets(line=None):
    section = (line if line is not None else read_line()).partition("## 系列与占比")[2].split("\n## ", 1)[0]
    rows = re.findall(r"^\|\s*`([a-z-]+)`\s*\|\s*([^|]+?)\s*\|\s*(\d+)%\s*\|\s*$", section, re.M)
    if len(rows) != len(SERIES_IDS) or {row[0] for row in rows} != SERIES_IDS or sum(
        int(row[2]) for row in rows
    ) != 100:
        raise ValueError("系列与占比须包含五个既定标识，目标占比合计须为 100%")
    return [{"id": key, "name": name, "target": int(weight)} for key, name, weight in rows]


def tags(extra):
    values = (extra or {}).get("series")
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(value for value in values if isinstance(value, str) and value in SERIES_IDS))


def title_key(title):
    return "".join(char for char in unicodedata.normalize("NFKC", title).casefold() if char.isalnum())


def url_key(url):
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                   if not k.casefold().startswith("utm_") and k.casefold() not in {"fbclid", "gclid"})
    return parts.netloc.casefold() + parts.path.rstrip("/") + ("?" + urlencode(query) if query else "")


def project_articles(db, topic_id):
    return db.execute(select(Article, ArticleEditorial.record).outerjoin(
        ArticleEditorial, ArticleEditorial.article_id == Article.id,
    ).where(Article.topic_id == topic_id).order_by(Article.id)).all()


def is_published(article, successful_ids):
    archive = (article.extra or {}).get("platform_archive")
    return (article.status == ArticleStatus.PUBLISHED or article.id in successful_ids
            or bool(isinstance(archive, dict) and archive and archive.get("kind") != "draft"))


def published_ids(db, topic_id):
    return set(db.scalars(select(PublishJob.article_id).join(Article).where(
        Article.topic_id == topic_id, PublishJob.status == JobStatus.SUCCESS,
    )))


def published_keys(db, topic_id):
    done = published_ids(db, topic_id)
    titles, urls = set(), set()
    rows = project_articles(db, topic_id)
    parents = {((record or {}).get("parent") or {}).get("id")
               for article, record in rows if is_published(article, done)}
    for article, _ in rows:
        if article.id not in parents and not is_published(article, done):
            continue
        extra = article.extra or {}
        metadata = [extra.get(key) for key in ("_tech_news", "candidate_angle", "platform_archive")]
        titles.update(title_key(title) for title in [article.title, *(
            row.get("source_title", "") for row in metadata if isinstance(row, dict)
        )] if title)
        urls.update(url_key(url) for row in [extra, *metadata] if isinstance(row, dict)
                    for url in (row.get("source_url"), row.get("url")) if isinstance(url, str) and url)
    return titles, urls


def matches_published(item, keys):
    titles, urls = keys
    return title_key(item["title"]) in titles or url_key(item["url"]) in urls


def stats(db, topic_id, line=None):
    successful = published_ids(db, topic_id)
    articles = project_articles(db, topic_id)
    groups = defaultdict(list)
    for article, history in articles:
        parent = (history or {}).get("parent") or {}
        extra = article.extra or {}
        package = (extra.get("_tech_news") or {}).get("package")
        # A parent and its platform variants count as one published work.
        key = ("package", package) if package else ("article", parent.get("id") or article.id)
        if extra.get("platform_archive") and not package:
            key = ("archive", title_key(article.title) or article.id)
        groups[key].append(article)
    published, drafts, weight = defaultdict(int), defaultdict(int), defaultdict(float)
    total = 0
    for group in groups.values():
        done = [a for a in group if is_published(a, successful)]
        pending = [a for a in group if a.status == ArticleStatus.DRAFT and a not in done]
        inherited = set(tags(group[0].extra))
        live_tags = inherited | {k for a in done for k in tags(a.extra)} if done else set()
        draft_tags = inherited | {k for a in pending for k in tags(a.extra)} if pending else set()
        for key in draft_tags:
            drafts[key] += 1
        if done:
            total += 1
            for key in live_tags:
                published[key] += 1
                weight[key] += 1 / len(live_tags)
    result = []
    for entry in targets(line):
        key = entry["id"]
        actual = round(weight[key] * 100 / total, 2) if total else 0
        result.append({**entry, "published": published[key], "drafts": drafts[key],
                       "actual": actual, "gap": round(entry["target"] - actual, 2)})
    return {"published_total": total, "series": result}
