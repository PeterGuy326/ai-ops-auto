"""Personal reference library. A delivery and all its references commit together."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, StringConstraints

from ..config import settings

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class Inbound(BaseModel):
    channel: Identifier
    message_id: Identifier
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=65536)]


_URL = re.compile(r"""https?://[^\s<>"'，。！？；、【】（）]+""", re.I)
_PLATFORMS = {
    "mp.weixin.qq.com": "公众号",
    "xiaohongshu.com": "小红书",
    "xhslink.com": "小红书",
    "douyin.com": "抖音",
    "zhihu.com": "知乎",
    "toutiao.com": "头条",
    "toutiaoimg.cn": "头条",
    "bilibili.com": "B站",
    "b23.tv": "B站",
}


def links(text: str) -> list[str]:
    urls = []
    for match in _URL.finditer(text):
        url = match[0].rstrip(".,!;:】」』")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        try:
            host = urlsplit(url).hostname
        except ValueError:
            continue
        if host and url not in urls:
            urls.append(url)
    return urls


def platform(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return next(
        (
            name
            for domain, name in _PLATFORMS.items()
            if host == domain or host.endswith("." + domain)
        ),
        "网页",
    )


@contextmanager
def database():
    root = settings.data_dir / "im"
    root.mkdir(mode=0o700, exist_ok=True, parents=True)
    with closing(sqlite3.connect(root / "library.sqlite3", timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS deliveries (
                id INTEGER PRIMARY KEY, channel TEXT NOT NULL, message_id TEXT NOT NULL,
                text TEXT NOT NULL, received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reply_at INTEGER, reply_attempts INTEGER NOT NULL DEFAULT 0,
                UNIQUE(channel, message_id)
            );
            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY, delivery_id INTEGER NOT NULL REFERENCES deliveries(id),
                action TEXT NOT NULL, url TEXT, platform TEXT, status TEXT NOT NULL,
                snapshot TEXT, tags TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS capture_leases (
                entry_id INTEGER PRIMARY KEY REFERENCES entries(id), expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS repeated_links (
                delivery_id INTEGER NOT NULL REFERENCES deliveries(id),
                entry_id INTEGER NOT NULL REFERENCES entries(id),
                PRIMARY KEY (delivery_id, entry_id)
            );
            CREATE TABLE IF NOT EXISTS removed_entries (
                entry_id INTEGER PRIMARY KEY REFERENCES entries(id)
            );
            CREATE INDEX IF NOT EXISTS entries_delivery ON entries(delivery_id);
            CREATE INDEX IF NOT EXISTS entries_pending ON entries(status, id);
            CREATE INDEX IF NOT EXISTS entries_url ON entries(url, id);
        """)
        with db:
            yield db


def receive(message: Inbound, *, reply: bool = False) -> dict:
    urls = links(message.text)
    with database() as db:
        inserted = db.execute(
            """INSERT INTO deliveries(channel,message_id,text,reply_at) VALUES (?,?,?,?)
               ON CONFLICT(channel,message_id) DO NOTHING""",
            (message.channel, message.message_id, message.text, 0 if reply else None),
        )
        delivery = db.execute(
            "SELECT id FROM deliveries WHERE channel=? AND message_id=?",
            (message.channel, message.message_id),
        ).fetchone()[0]
        if inserted.rowcount:
            for url in urls:
                existing = db.execute(
                    """SELECT id FROM entries WHERE url=?
                       AND id NOT IN (SELECT entry_id FROM removed_entries)
                       ORDER BY id LIMIT 1""", (url,),
                ).fetchone()
                if existing:
                    db.execute("INSERT INTO repeated_links VALUES (?,?)", (delivery, existing["id"]))
                else:
                    db.execute(
                        """INSERT INTO entries(delivery_id,action,url,platform,status)
                           VALUES (?,'forward',?,?,'pending')""", (delivery, url, platform(url)),
                    )
            if not urls:
                db.execute(
                    "INSERT INTO entries(delivery_id,action,status) VALUES (?,'note','saved')",
                    (delivery,),
                )
        entries = db.execute(
            """SELECT id,action FROM entries WHERE delivery_id=?
               UNION ALL
               SELECT e.id,e.action FROM entries e JOIN repeated_links r ON r.entry_id=e.id
               WHERE r.delivery_id=? ORDER BY id""", (delivery, delivery),
        ).fetchall()
    return {
        "duplicate": not bool(inserted.rowcount),
        "action": entries[0]["action"],
        "ids": [row["id"] for row in entries],
    }


_VISIBLE_ENTRIES = """
    SELECT e.id, e.action, e.url, e.platform, e.status, e.tags, e.snapshot,
           d.channel, d.message_id, d.text, d.received_at
    FROM entries e JOIN deliveries d ON d.id=e.delivery_id
    WHERE e.id NOT IN (SELECT entry_id FROM removed_entries)
"""


def _entry(row):
    return {**row, "tags": json.loads(row["tags"]),
            "snapshot": json.loads(row["snapshot"]) if row["snapshot"] else None}


def list_entries(action: Literal["forward", "note"] | None, limit: int, before: int | None,
                 tag: str | None = None):
    with database() as db:
        rows = db.execute(
            _VISIBLE_ENTRIES + """
               AND (? IS NULL OR e.action=?) AND (? IS NULL OR e.id<?)
               AND (? IS NULL OR EXISTS (SELECT 1 FROM json_each(e.tags) WHERE value=?))
               ORDER BY e.id DESC LIMIT ?""",
            (action, action, before, before, tag, tag, limit),
        ).fetchall()
    return [_entry(row) for row in rows]


def entries_by_id(ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    with database() as db:
        return {
            row["id"]: _entry(row) for row in db.execute(
                _VISIBLE_ENTRIES + f" AND e.id IN ({placeholders})", ids
            )
        }


def set_tags(entry_id: int, tags: list[str]) -> bool:
    with database() as db:
        return bool(
            db.execute(
                """UPDATE entries SET tags=? WHERE id=?
                   AND id NOT IN (SELECT entry_id FROM removed_entries)""",
                (json.dumps(list(dict.fromkeys(tags))), entry_id),
            ).rowcount
        )


def remove(entry_id: int) -> bool:
    with database() as db:
        return bool(db.execute(
            """INSERT OR IGNORE INTO removed_entries
               SELECT id FROM entries WHERE id=?""", (entry_id,),
        ).rowcount)


def capture(entry_id: int) -> None:
    from .snapshot import SnapshotUnavailable, fetch

    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT url FROM entries WHERE id=? AND status='pending'
               AND id NOT IN (SELECT entry_id FROM removed_entries)""", (entry_id,)
        ).fetchone()
        if row is None:
            return
        lease = db.execute(
            """
            INSERT INTO capture_leases(entry_id,expires_at) VALUES (?,CAST(strftime('%s','now') AS INTEGER)+60)
            ON CONFLICT(entry_id) DO UPDATE SET expires_at=excluded.expires_at
            WHERE capture_leases.expires_at<=CAST(strftime('%s','now') AS INTEGER)
        """,
            (entry_id,),
        )
        if not lease.rowcount:
            return
    try:
        snapshot = fetch(row["url"])
        status = "captured"
    except SnapshotUnavailable as exc:
        snapshot = {"reason": str(exc)}
        status = "unavailable"
    with database() as db:
        db.execute("DELETE FROM capture_leases WHERE entry_id=?", (entry_id,))
        db.execute(
            """UPDATE entries SET status=?,snapshot=? WHERE id=? AND status='pending'""",
            (status, json.dumps(snapshot, ensure_ascii=False), entry_id),
        )


def capture_pending() -> bool:
    with database() as db:
        row = db.execute(
            """SELECT id FROM entries LEFT JOIN capture_leases ON entry_id=id
               WHERE status='pending' AND id NOT IN (SELECT entry_id FROM removed_entries)
               AND (expires_at IS NULL OR expires_at<=CAST(strftime('%s','now') AS INTEGER))
               ORDER BY id LIMIT 1"""
        ).fetchone()
    if row:
        capture(row["id"])
    return row is not None
