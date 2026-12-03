"""Private local corpus, with a durable send reservation before any external call."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..core.private_files import protect_private_path
from .base import Receipt

_SCHEMA = """
CREATE TABLE IF NOT EXISTS im_messages (
    id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    peer TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    text TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    context_tag TEXT NOT NULL,
    principal TEXT NOT NULL,
    status TEXT NOT NULL,
    code TEXT NOT NULL,
    platform_id TEXT,
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS im_messages_window ON im_messages(sent_at, direction);
CREATE TABLE IF NOT EXISTS taste_records (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS taste_records_window ON taste_records(occurred_at);
CREATE TABLE IF NOT EXISTS mobile_shares (
    id TEXT PRIMARY KEY,
    principal TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    payload TEXT NOT NULL,
    received_at TEXT NOT NULL
);
"""

_COLUMNS = """
id, channel, peer, direction, text, sent_at, context_tag, principal, status, code,
platform_id, details
"""


def timestamp(value: datetime | None = None) -> str:
    if value is not None and value.utcoffset() is None:
        raise ValueError("timestamp requires an explicit time zone")
    return (value or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="microseconds")


def unpack(row: sqlite3.Row) -> dict:
    record = dict(row)
    record["details"] = json.loads(record["details"])
    return record


class Store:
    def __init__(self, root: Path):
        self.path = root / "personal-profile" / "profile.db"

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        protect_private_path(self.path.parent, directory=True)
        self.path.touch(mode=0o600, exist_ok=True)
        protect_private_path(self.path)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.executescript(_SCHEMA)
            with db:
                yield db
        finally:
            db.close()

    def reserve(self, row: dict) -> tuple[dict, bool]:
        with self.connect() as db:
            return self.insert_message(db, row)

    @staticmethod
    def insert_message(db, row: dict) -> tuple[dict, bool]:
        values = {**row, "details": json.dumps(row.get("details", {}), sort_keys=True)}
        cursor = db.execute(f"""
            INSERT INTO im_messages ({_COLUMNS}) VALUES (
                :id, :channel, :peer, :direction, :text, :sent_at, :context_tag, :principal,
                :status, :code, :platform_id, :details
            ) ON CONFLICT(id) DO NOTHING
        """, values)
        stored = db.execute("SELECT * FROM im_messages WHERE id = ?", (row["id"],)).fetchone()
        return unpack(stored), cursor.rowcount == 1

    def finish(self, send_id: str, receipt: Receipt) -> dict:
        with self.connect() as db:
            db.execute(
                """UPDATE im_messages SET status=?, code=?, platform_id=?
                   WHERE id=? AND status='pending'""",
                (receipt.status, receipt.code, receipt.platform_id, send_id),
            )
            return unpack(db.execute("SELECT * FROM im_messages WHERE id=?", (send_id,)).fetchone())

    def outbound(self, limit: int) -> list[dict]:
        with self.connect() as db:
            return [
                display_status(unpack(row))
                for row in db.execute(
                    """SELECT * FROM im_messages WHERE direction='out'
                       ORDER BY sent_at DESC, id DESC LIMIT ?""",
                    (limit,),
                )
            ]


def display_status(record: dict) -> dict:
    cutoff = timestamp(datetime.now(UTC) - timedelta(minutes=2))
    if record["status"] == "pending" and record["sent_at"] < cutoff:
        return {**record, "status": "unknown", "code": "receipt_not_persisted"}
    return record
