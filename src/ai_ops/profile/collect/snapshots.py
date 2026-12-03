"""Enrich explicit shares using the existing reference library's public-page reader."""

import json
from importlib import import_module

from ...personal_im.store import Store, timestamp

_SOURCES = ("feishu", "dingtalk", "wecom", "ios")


def collect(store: Store, limit: int = 10, *, retry_failed: bool = False) -> dict:
    try:
        snapshot = import_module("ai_ops.im.snapshot")
    except ModuleNotFoundError as exc:
        if exc.name not in {"ai_ops.im", "ai_ops.im.snapshot"}:
            raise
        return {"state": "reader_missing", "captured": 0, "unavailable": 0}

    with store.connect() as db:
        pending = db.execute("""
            SELECT id, details FROM taste_records
            WHERE source IN (?, ?, ?, ?) AND json_extract(details, '$.url') IS NOT NULL
              AND (json_extract(details, '$.snapshot_status') IS NULL OR
                   (? AND json_extract(details, '$.snapshot_status') = 'unavailable'))
            ORDER BY recorded_at, id LIMIT ?
        """, (*_SOURCES, retry_failed, limit)).fetchall()

    outcomes = {"captured": 0, "unavailable": 0}
    for item in pending:
        details = json.loads(item["details"])
        try:
            page = snapshot.fetch(details["url"])
        except snapshot.SnapshotUnavailable:
            status = "unavailable"
        else:
            status = "captured"
            details.update(
                snapshot={key: page.get(key) for key in ("final_url", "text", "cover", "images", "published_at")},
                author=page.get("author"), structure=page.get("structure") or {},
                image_count=len(page.get("images") or []),
                has_cover=bool(details.get("has_cover") or page.get("cover")),
                title=details.get("title") or page.get("title"),
            )
        details.update(snapshot_status=status, snapshot_checked_at=timestamp())
        with store.connect() as db:
            changed = db.execute("""
                UPDATE taste_records SET details=? WHERE id=? AND details=?
            """, (json.dumps(details, ensure_ascii=False, sort_keys=True), item["id"], item["details"])).rowcount
        outcomes[status] += changed
    return {"state": "complete", **outcomes}
