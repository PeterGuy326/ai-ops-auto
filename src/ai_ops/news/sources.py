"""Discovery from first-party technology feeds. All timestamps include an offset."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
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
    try:
        root = ElementTree.fromstring(xml)
    except (ElementTree.ParseError, LookupError) as exc:
        raise ValueError("地址未返回有效的 RSS 或 Atom XML 文档") from exc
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
def ledger(directory: Path, *, seed_defaults=True):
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
            if seed_defaults:
                db.executemany("INSERT OR IGNORE INTO feeds(name,url) VALUES (?,?)", FEEDS.items())
        with db:
            yield db
    finally:
        db.close()


class FeedConflict(ValueError):
    """A different subscription already uses the name or URL."""


class FeedNotFound(ValueError):
    """No subscription exists under the supplied name."""


class FeedDNSUnavailable(OSError):
    """The public DNS service could not supply a usable response."""


_PROXY_FAKE_IPS = ipaddress.ip_network("198.18.0.0/15")


async def public_dns_addresses(host: str):
    # Some desktop tunnel proxies replace every DNS answer with a benchmarking IP.
    # Obtain real addresses over a fixed HTTPS endpoint; never connect to the alias.
    async with httpx.AsyncClient(timeout=6, trust_env=False) as client:
        async def lookup(record_type):
            try:
                response = await client.get(
                    "https://cloudflare-dns.com/dns-query", params={"name": host, "type": record_type},
                    headers={"Accept": "application/dns-json"},
                )
                response.raise_for_status()
                payload = response.json()
                if payload["Status"] not in (0, 3):  # NOERROR or NXDOMAIN
                    raise ValueError("DNS query failed")
                return [
                    ipaddress.ip_address(row["data"])
                    for row in payload.get("Answer", [])
                    if row["type"] == record_type
                ]
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                raise FeedDNSUnavailable("公共 DNS 解析服务暂时不可用，请稍后重试") from exc

        ipv4, ipv6 = await asyncio.gather(lookup(1), lookup(28))
    return ipv4 + ipv6


class PublicFeedTransport(httpx.AsyncHTTPTransport):
    """Connect to a checked IP while keeping the feed hostname for TLS and HTTP."""

    def __init__(self):
        # Different feed hostnames may share one IP, but not a TLS connection.
        super().__init__(limits=httpx.Limits(max_keepalive_connections=0))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.scheme != "https" or not url.host or url.userinfo:
            raise ValueError("请提供公开 HTTPS RSS/Atom 地址，网址不能含用户名或密码")
        host = url.raw_host.decode("ascii")
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            records = await asyncio.get_running_loop().getaddrinfo(
                host, url.port or 443, type=socket.SOCK_STREAM
            )
            addresses = list(dict.fromkeys(ipaddress.ip_address(r[4][0]) for r in records))
            if "." in host and addresses and all(ip in _PROXY_FAKE_IPS for ip in addresses):
                addresses = await public_dns_addresses(host)
        if not addresses or any(
            not ip.is_global or ip.is_multicast or ip.is_reserved
            or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)
            for ip in addresses
        ):
            raise ValueError("订阅地址必须指向公网 IP")
        for index, address in enumerate(addresses):
            pinned = httpx.Request(
                request.method, url.copy_with(host=str(address)),
                headers=request.headers, stream=request.stream,
                extensions={**request.extensions, "sni_hostname": host},
            )
            try:
                return await super().handle_async_request(pinned)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if index == len(addresses) - 1:
                    raise


def feed_client():
    return httpx.AsyncClient(transport=PublicFeedTransport(), timeout=25)


async def read_feed(client, name, url, headers=None):
    # Follow redirects manually so intermediate response bodies aren't downloaded.
    async with asyncio.timeout(25):
        for _ in range(10):
            async with client.stream("GET", url, headers=headers) as response:
                if response.next_request is not None:
                    url = response.next_request.url
                    continue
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
    raise ValueError("订阅地址重定向次数过多")


async def subscribe(directory: Path, name: str, url: str, *, seed_defaults=True):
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
    async with feed_client() as client:
        stories, _, _ = await read_feed(client, name, url)
        if stories is None:
            raise ValueError("订阅站点返回 304，未提供可验证的 RSS 或 Atom 文档")
    with ledger(directory, seed_defaults=seed_defaults) as db:
        try:
            changed = db.execute(
                """INSERT INTO feeds(name,url) VALUES (?,?)
                   ON CONFLICT(name) DO UPDATE SET enabled=1,etag=NULL,modified=NULL
                   WHERE feeds.url=excluded.url""", (name, url),
            )
        except sqlite3.IntegrityError as exc:
            raise FeedConflict("这个订阅地址已使用其他名称添加") from exc
        if not changed.rowcount:
            raise FeedConflict("已有同名订阅，请给新来源使用独立名称")
    return {"name": name, "url": url, "enabled": True}


def pause_subscription(directory: Path, name: str, *, seed_defaults=True):
    with ledger(directory, seed_defaults=seed_defaults) as db:
        changed = db.execute("UPDATE feeds SET enabled=0 WHERE name=?", (name,))
        if not changed.rowcount:
            raise FeedNotFound("未找到该订阅名称")
        url = db.execute("SELECT url FROM feeds WHERE name=?", (name,)).fetchone()["url"]
    return {"name": name, "url": url, "enabled": False}


async def resume_subscription(directory: Path, name: str, *, seed_defaults=True):
    with ledger(directory, seed_defaults=seed_defaults) as db:
        row = db.execute("SELECT url,enabled FROM feeds WHERE name=?", (name,)).fetchone()
    if row is None:
        raise FeedNotFound("未找到该订阅名称")
    if row["enabled"]:
        return {"name": name, "url": row["url"], "enabled": True}
    return await subscribe(directory, name, row["url"], seed_defaults=seed_defaults)


async def discover(directory: Path, hours: float, query: str = "", *, seed_defaults=True) -> tuple[list[Story], dict]:
    with ledger(directory, seed_defaults=seed_defaults) as db:
        feeds = db.execute("SELECT * FROM feeds WHERE enabled=1 ORDER BY name").fetchall()
    async with feed_client() as client:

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
    with ledger(directory, seed_defaults=seed_defaults) as db:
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
