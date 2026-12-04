"""Read the three profile libraries through stable provenance records."""

import json
import sqlite3

from ..config import settings
from ..personal_im.store import Store, unpack
from .collect import baidu_pan, feishu


def records(store: Store, since: str, until: str) -> tuple[dict, dict]:
    with store.connect() as db:
        corpus = [unpack(row) for row in db.execute("""
            SELECT * FROM im_messages
            WHERE sent_at >= ? AND sent_at < ?
                AND (direction='out' OR (direction='in' AND context_tag IN ('note', 'own_comment')))
            ORDER BY sent_at, id
        """, (since, until))]
        taste = [
            {**row, "details": json.loads(row["details"])}
            for row in db.execute("""
                SELECT id, source, occurred_at, details FROM taste_records
                WHERE occurred_at >= ? AND occurred_at < ? ORDER BY occurred_at, id
            """, (since, until))
        ]
    errors = {}
    if settings.profile_feishu_reference_owner:
        try:
            taste.extend(feishu.collect(settings.data_dir, settings.profile_feishu_reference_owner, since, until))
        except (OSError, ValueError, sqlite3.Error):
            errors["feishu_reference"] = "参考库暂不可读取，请核对本地版本与权限"
    try:
        materials = baidu_pan.collect(settings.data_dir, since, until)
    except (OSError, ValueError, OverflowError):
        errors["baidu_pan"] = "素材登记暂不可读取，请核对同步状态文件"
        materials = []
    taste.sort(key=lambda row: (row["occurred_at"], row["id"]))
    materials.sort(key=lambda row: (row["occurred_at"], row["id"]))
    return {"materials": materials, "corpus": corpus, "taste": taste}, errors


def summary(libraries: dict) -> dict:
    result = {}
    for name, rows in libraries.items():
        sources: dict[str, dict] = {}
        for row in rows:
            if name == "corpus":
                source = row["channel"]
                steps = 0 if row["direction"] == "out" else 1
            else:
                source = row["source"]
                steps = (row["details"] if name == "taste" else row)["capture_steps"]
            item = sources.setdefault(source, {"count": 0, "steps": set()})
            item["count"] += 1
            item["steps"].add(steps)
        result[name] = {
            "total": len(rows),
            "sources": [
                {"name": source, "count": item["count"], "capture_steps": sorted(item["steps"])}
                for source, item in sorted(sources.items())
            ],
        }
    return result
