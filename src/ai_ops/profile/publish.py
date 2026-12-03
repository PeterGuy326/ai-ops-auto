"""Publish immutable, private versions of the weekly style files."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from ..core.private_files import private_tempfile, protect_private_path
from ..personal_im.store import Store, timestamp
from .distill import digest, distill

_HISTORY = """CREATE TABLE IF NOT EXISTS profile_runs (
    version TEXT PRIMARY KEY, since TEXT NOT NULL, until TEXT NOT NULL,
    created_at TEXT NOT NULL, report TEXT NOT NULL
)"""


def _write(path: Path, value: dict) -> None:
    fd, temporary = private_tempfile(dir=path.parent, prefix=".profile-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def publish(store: Store, since: str, until: str) -> dict:
    report = distill(store, since, until)
    version = digest(report)
    root = store.path.parent / "styles" / version
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    protect_private_path(root, directory=True)
    created_at = timestamp()

    with store.connect() as db:
        db.execute(_HISTORY)
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT report FROM profile_runs WHERE version = ?", (version,)).fetchone()
        if existing:
            return json.loads(existing["report"])

        files = ["peter-voice.json", "topic-priority.json"]
        _write(root / files[0], {**report["voice"], "version": version})
        _write(root / files[1], {**report["directions"], "version": version})
        for author in report["taste"]:
            name = f"taste-{digest({'platform': author['platform'], 'author': author['author']})}.json"
            author["file"] = name
            files.append(name)
            _write(root / name, {**author, "version": version})

        report.update(version=version, created_at=created_at, files=files)
        db.execute("INSERT INTO profile_runs VALUES (?, ?, ?, ?, ?)", (
            version, since, until, created_at, json.dumps(report, ensure_ascii=False),
        ))
    return report


def history(store: Store) -> tuple[dict | None, dict | None]:
    with store.connect() as db:
        db.execute(_HISTORY)
        newest = db.execute(
            "SELECT since, until, report FROM profile_runs ORDER BY until DESC, created_at DESC LIMIT 1",
        ).fetchone()
        if not newest:
            return None, None
        end = datetime.fromisoformat(newest["since"])
        window = datetime.fromisoformat(newest["until"]) - end
        previous = db.execute("""
            SELECT report FROM profile_runs WHERE since=? AND until=?
            ORDER BY created_at DESC LIMIT 1
        """, (timestamp(end - window), timestamp(end))).fetchone()
    return json.loads(newest["report"]), json.loads(previous["report"]) if previous else None


def diff(latest: dict, previous: dict | None) -> dict | None:
    if previous is None:
        return None
    old_topics = {row["name"] for row in previous["directions"]["topics"]}
    old_authors = {(row["platform"], row["author"]) for row in previous["taste"]}
    return {
        "counts": {name: data["total"] - previous["libraries"][name]["total"]
                   for name, data in latest["libraries"].items()},
        "new_topics": [row for row in latest["directions"]["topics"] if row["name"] not in old_topics],
        "new_authors": [{"author": row["author"], "platform": row["platform"]} for row in latest["taste"]
                        if (row["platform"], row["author"]) not in old_authors],
    }


def overview(store: Store) -> dict:
    from .library import records, summary

    libraries, errors = records(store, "", timestamp(datetime.now().astimezone() + timedelta(seconds=1)))
    latest, previous = history(store)
    top = {}
    for name, rows in libraries.items():
        items = []
        for row in reversed(rows[-10:]):
            if name == "taste":
                data = row["details"]
                title = data.get("title") or data.get("url") or data.get("platform")
                item = {"id": row["id"], "source": row["source"], "title": title, "occurred_at": row["occurred_at"]}
            elif name == "materials":
                item = {"id": row["id"], "source": row["source"], "title": row["local_path"],
                        "occurred_at": row["occurred_at"]}
            else:
                item = {"id": row["id"], "source": row["channel"], "title": row["text"][:100],
                        "occurred_at": row["sent_at"]}
            items.append(item)
        top[name] = items
    return {
        "libraries": summary(libraries), "recent": top, "source_errors": errors,
        "latest": latest, "diff": diff(latest, previous) if latest else None,
    }
