"""Discovery from first-party technology feeds. All timestamps include an offset."""

from __future__ import annotations

import asyncio
import hashlib
import re
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
import sqlite3
from urllib.parse import urldefrag, urljoin, urlsplit
from xml.etree import ElementTree

import httpx

FEEDS = {
    "NVIDIA": "https://nvidianews.nvidia.com/releases.xml",
    "GitHub": "https://github.blog/feed/",
    "Google": "https://blog.google/rss/",
}
SIGNALS = re.compile(
    r"\b(launch\w*|release\w*|introduc\w*|model|open source|CEO|GPU|chip|agent|AI)\b", re.I
)


@dataclass(frozen=True)
class Story:
    source: str
    title: str
    url: str
    published: str
    excerpt: str
    first_seen: str | None = None

    @property
    def key(self) -> str:
        return hashlib.sha256(self.url.encode()).hexdigest()[:20]

    def age_hours(self, now: datetime) -> float:
        return (now - datetime.fromisoformat(self.published)).total_seconds() / 3600

    def score(self, now: datetime) -> float:
        return round(
            40 / (1 + self.age_hours(now) / 12)
            + 6 * min(4, len(set(x.lower() for x in SIGNALS.findall(self.title)))),
            1,
        )

    def summary(self, now: datetime) -> dict:
        return {
            **{k: v for k, v in asdict(self).items() if k != "excerpt"},
            "id": self.key,
            "score": self.score(now),
        }


ATOM = "{http://www.w3.org/2005/Atom}"


def from_feed(name: str, xml: bytes, base_url: str = "") -> list[Story]:
    root = ElementTree.fromstring(xml)
    atom = root.tag == ATOM + "feed"
    if not atom and root.find("channel") is None:
        raise ValueError("地址未返回 RSS 2.0 或 Atom feed")
    stories = []
    for node in root.findall(ATOM + "entry" if atom else "./channel/item"):
        if atom:
            title = node.findtext(ATOM + "title", "")
            url = next(
                (
                    a.get("href", "")
                    for a in node.findall(ATOM + "link")
                    if a.get("rel", "alternate") == "alternate"
                ),
                "",
            )
            date = node.findtext(ATOM + "published") or node.findtext(ATOM + "updated", "")
            raw = node.findtext(ATOM + "content") or node.findtext(ATOM + "summary", "")
        else:
            title, url, date = (node.findtext(k, "") for k in ("title", "link", "pubDate"))
            raw = (
                node.findtext("content")
                or node.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                or node.findtext("description", "")
            )
        url = urldefrag(urljoin(base_url, url.strip())).url if url.strip() else ""
        if not title.strip() or urlsplit(url).scheme != "https" or not date.strip():
            continue
        try:
            published = (
                datetime.fromisoformat(date.strip())
                if atom
                else parsedate_to_datetime(date.strip())
            )
            if published.tzinfo is None:
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        raw = raw.removeprefix("<![CDATA[").removesuffix("]]>")
        excerpt = " ".join(unescape(re.sub(r"<[^>]*>", " ", raw)).split())[:6000]
        stories.append(
            Story(name, title.strip(), url, published.astimezone(UTC).isoformat(), excerpt)
        )
    return stories


@contextmanager
def ledger(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "subscriptions.db", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS feeds(
                name TEXT PRIMARY KEY, url TEXT NOT NULL UNIQUE, enabled INTEGER NOT NULL DEFAULT 1,
                etag TEXT, modified TEXT, last_check TEXT, last_error TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS stories(
                source TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL, published TEXT NOT NULL,
                excerpt TEXT NOT NULL, first_seen TEXT NOT NULL, PRIMARY KEY(source,url))""")
            # Disabled subscriptions retain their row, including the initial defaults.
            db.executemany("INSERT OR IGNORE INTO feeds(name,url) VALUES (?,?)", FEEDS.items())
        with db:
            yield db
    finally:
        db.close()


async def read_feed(client, name, url, headers=None):
    async with client.stream("GET", url, headers=headers) as response:
        if response.status_code == 304:
            return None, None, None
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > 8 * 1024 * 1024:
                raise ValueError("订阅响应超过 8 MiB")
        return (
            from_feed(name, bytes(data), str(response.url)),
            response.headers.get("etag"),
            response.headers.get("last-modified"),
        )


async def subscribe(directory: Path, name: str, url: str):
    name, url = name.strip(), url.strip()
    parts = urlsplit(url)
    if (
        not name
        or parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
    ):
        raise ValueError("请提供名称及公开 HTTPS RSS/Atom 地址")
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
        await read_feed(client, name, url)
    with ledger(directory) as db:
        row = db.execute("SELECT url FROM feeds WHERE name=?", (name,)).fetchone()
        if row and row["url"] != url:
            raise ValueError("已有同名订阅，请给新来源使用独立名称")
        db.execute(
            """INSERT INTO feeds(name,url) VALUES (?,?)
                      ON CONFLICT(name) DO UPDATE SET enabled=1,etag=NULL,modified=NULL""",
            (name, url),
        )


async def discover(directory: Path, hours: float, query: str = "") -> tuple[list[Story], dict]:
    with ledger(directory) as db:
        feeds = db.execute("SELECT * FROM feeds WHERE enabled=1 ORDER BY name").fetchall()
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:

        async def get(feed):
            headers = {
                k: val
                for k, val in (
                    ("If-None-Match", feed["etag"]),
                    ("If-Modified-Since", feed["modified"]),
                )
                if val
            }
            return await read_feed(client, feed["name"], feed["url"], headers)

        batches = await asyncio.gather(*(get(feed) for feed in feeds), return_exceptions=True)
    now = datetime.now(UTC)
    errors = {}
    with ledger(directory) as db:
        for feed, batch in zip(feeds, batches):
            source = feed["name"]
            if isinstance(batch, BaseException):
                errors[source] = type(batch).__name__
            else:
                stories, etag, modified = batch
                if stories is not None:
                    db.executemany(
                        """INSERT INTO stories(source,url,title,published,excerpt,first_seen)
                        VALUES (?,?,?,?,?,?) ON CONFLICT(source,url) DO UPDATE SET
                        title=excluded.title, excerpt=excluded.excerpt, published=excluded.published""",
                        [
                            (source, s.url, s.title, s.published, s.excerpt, now.isoformat())
                            for s in stories
                        ],
                    )
                    db.execute(
                        "UPDATE feeds SET etag=?,modified=? WHERE name=?", (etag, modified, source)
                    )
            db.execute(
                "UPDATE feeds SET last_check=?,last_error=? WHERE name=?",
                (now.isoformat(), errors.get(source), source),
            )
        rows = db.execute(
            """SELECT s.* FROM stories s JOIN feeds f ON f.name=s.source
                             WHERE f.enabled=1 AND s.published BETWEEN ? AND ?
                             ORDER BY s.first_seen, s.source""",
            ((now - timedelta(hours=hours)).isoformat(), now.isoformat()),
        ).fetchall()
    unique = {}
    for row in rows:
        story = Story(**dict(row))
        if query.casefold() in story.title.casefold():
            unique.setdefault(story.key, story)
    return sorted(unique.values(), key=lambda s: (s.score(now), s.published), reverse=True), errors
