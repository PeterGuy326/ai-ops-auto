"""Read only the existing private Feishu bot's own archived deliveries."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from ...personal_im.inbound import link_origin, public_link
from ...personal_im.store import timestamp


def collect(data_dir: Path, owner: str, since: str, until: str) -> list[dict]:
    path = data_dir / "im" / "library.sqlite3"
    if not path.is_file():
        return []

    # The reply marker identifies private, allowlisted bot deliveries. This reader
    # excludes submissions made through the reference library's legacy API.
    rows = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        records = db.execute("""
            WITH reference_deliveries AS (
                SELECT e.delivery_id, e.id AS entry_id FROM entries e
                UNION
                SELECT r.delivery_id, r.entry_id FROM repeated_links r
            )
            SELECT e.id, e.url, e.snapshot, e.tags, d.received_at, d.message_id
            FROM reference_deliveries v
            JOIN entries e ON e.id=v.entry_id
            JOIN deliveries d ON d.id=v.delivery_id
            WHERE e.action='forward' AND d.channel='feishu'
              AND (d.reply_at IS NOT NULL OR d.reply_attempts > 0)
              AND e.id NOT IN (SELECT entry_id FROM removed_entries)
        """)
        for item in records:
            received = datetime.fromisoformat(item["received_at"])
            occurred_at = timestamp(received if received.tzinfo else received.replace(tzinfo=UTC))
            if not since <= occurred_at < until:
                continue
            try:
                url = public_link(item["url"])
            except ValueError:
                continue
            platform, kind = link_origin(url)
            snap = json.loads(item["snapshot"]) if item["snapshot"] else {}
            rows.append({
                "id": f"feishu-reference:{item['message_id']}:{item['id']}", "source": "feishu_reference",
                "occurred_at": occurred_at, "details": {
                    "authorization": "feishu_private_reference", "owner": owner,
                    "source_id": item["message_id"], "url": url, "platform": platform,
                    "content_type": kind, "action": "collect", "action_label": "认可形式",
                    "author": snap.get("author"), "title": snap.get("title"), "topics": json.loads(item["tags"]),
                    "structure": snap.get("structure") or {}, "image_count": len(snap.get("images") or []),
                    "has_cover": bool(snap.get("cover")), "capture_steps": 1,
                },
            })
    return rows
