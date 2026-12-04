"""Source ledgers, editorial decisions and handoffs scoped to one creator project."""

from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from hashlib import sha256
import json
import re
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import select

from ..core.models import CandidateAnglePlan

from . import series, sources, workflow


class CandidateMissing(ValueError):
    pass


class CandidateNotApproved(ValueError):
    pass


def directory(topic_id: int):
    if type(topic_id) is not int or topic_id < 1:
        raise ValueError("请选择有效的创作项目")
    return workflow.root().parent / "project-news" / str(topic_id)


@contextmanager
def ledger(topic_id: int):
    with sources.ledger(directory(topic_id), seed_defaults=False) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS project_settings (
            name TEXT PRIMARY KEY, value TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS candidates (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL,
            url TEXT NOT NULL, summary TEXT NOT NULL, created TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', decided_at TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS handoffs (
            candidate_id TEXT NOT NULL, author TEXT NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY(candidate_id,author))""")
        db.execute("""CREATE TABLE IF NOT EXISTS candidate_workflow (
            candidate_id TEXT PRIMARY KEY REFERENCES candidates(id),
            classification TEXT, offered_at TEXT, draft_requested INTEGER NOT NULL DEFAULT 0,
            retry_at TEXT)""")
        yield db


RULES = {"criteria": "", "keywords": []}
BINDING = {"group": "", "roles": {}, "recipient": "", "repository": ""}


POLICY = {"mode": "guided", "candidate_id": None, "automation_id": None}
SETTINGS = {"rules": RULES, "binding": BINDING, "policy": POLICY, "poll": {}, "run": {}}


def setting(db, name):
    row = db.execute("SELECT value FROM project_settings WHERE name=?", (name,)).fetchone()
    return json.loads(row["value"]) if row else SETTINGS[name].copy()


def save_setting(topic_id, name, value):
    with ledger(topic_id) as db:
        db.execute("""INSERT INTO project_settings(name,value) VALUES (?,?)
            ON CONFLICT(name) DO UPDATE SET value=excluded.value""", (name, json.dumps(value)))
    return value


def legacy_approvals(topic_id: int):
    # A stored project ID and the old workflow's recorded decision are both required.
    for path in workflow.root().glob("*/proposal.json"):
        try:
            p = workflow.load(path)
        except (OSError, ValueError):
            continue
        if not isinstance(p, dict) or p.get("topic_id") != topic_id or p.get("status") != "approved" or not p.get("decided_at"):
            continue
        story = p["story"]
        yield {
            "id": "orca-" + p["code"], "title": story["title"], "source": story["source"],
            "url": story["url"], "summary": p.get("brief") or story.get("excerpt", ""),
            "created": p["created_at"], "status": "approved", "decided_at": p["decided_at"],
            "topic_id": topic_id, "handoffs": p.get("team_research", {}),
        }


def candidate(topic_id, candidate_id):
    if candidate_id.startswith("orca-"):
        for item in legacy_approvals(topic_id):
            if item["id"] == candidate_id:
                return item
    else:
        with ledger(topic_id) as db:
            row = db.execute("SELECT * FROM candidates WHERE id=?", (candidate_id,)).fetchone()
            if row:
                notes = db.execute("SELECT author,body FROM handoffs WHERE candidate_id=?", (candidate_id,))
                return {**dict(row), "topic_id": topic_id, "handoffs": dict(notes)}
    raise CandidateMissing("本项目没有这条选题")


def approved_candidate(topic_id: int, candidate_id: str) -> dict:
    item = candidate(topic_id, candidate_id)
    if item["status"] != "approved":
        raise CandidateNotApproved("这条选题尚未获批")
    return item


def add_manual(topic_id, title, summary, url="", *, identity=None, source="手填"):
    if not title.strip():
        raise ValueError("请填写选题标题")
    if url:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("来源链接须为 HTTPS 网址")
    with ledger(topic_id) as db:
        db.execute("BEGIN IMMEDIATE")
        if identity is None:
            source_key, normalized_title = series.url_key(url), series.title_key(title)
            earlier = next((row["id"] for row in db.execute(
                "SELECT id,title,url FROM candidates ORDER BY status='approved' DESC,created,id")
                if series.title_key(row["title"]) == normalized_title
                or (source_key and series.url_key(row["url"]) == source_key)), None)
            identity = earlier or uuid4().hex[:12].upper()
        db.execute("""INSERT INTO candidates(id,title,source,url,summary,created)
            VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
            (identity, title, source, url, summary, datetime.now(UTC).isoformat()))
    return candidate(topic_id, identity)


def decide(topic_id, candidate_id, status, *, request_draft=False):
    if status not in {"approved", "skipped", "pending"}:
        raise ValueError("选题状态无效")
    with ledger(topic_id) as db:
        db.execute("BEGIN IMMEDIATE")
        policy = setting(db, "policy")
        check_focus(policy, candidate_id)
        if request_draft:
            offered = db.execute("SELECT offered_at FROM candidate_workflow WHERE candidate_id=?",
                                 (candidate_id,)).fetchone()
            if status != "approved" or policy["mode"] != "autonomous" or not offered or not offered[0]:
                raise CandidateNotApproved("请先由自动化送审，再为该题批准排队出稿")
        # Repeating a decision keeps the first recorded decision time.
        result = db.execute("""UPDATE candidates SET
            decided_at=CASE WHEN status=? THEN decided_at ELSE ? END, status=? WHERE id=?""",
            (status, None if status == "pending" else datetime.now(UTC).isoformat(), status, candidate_id))
        if not result.rowcount:
            raise CandidateMissing("本项目没有这条可修改的选题")
        db.execute("""INSERT INTO candidate_workflow(candidate_id,draft_requested)
            VALUES (?,?) ON CONFLICT(candidate_id) DO UPDATE SET
            draft_requested=excluded.draft_requested, retry_at=NULL""",
            (candidate_id, int(status == "approved" and request_draft)))
    return candidate(topic_id, candidate_id)


async def scan(topic_id, hours=168, query="", *, session=None):
    stories, errors = await sources.discover(directory(topic_id), hours, query, seed_defaults=False)
    published = series.published_keys(session, topic_id) if session is not None else (set(), set())
    with ledger(topic_id) as db:
        db.execute("BEGIN IMMEDIATE")
        urls, titles = {}, {}
        for row in db.execute("SELECT id,title,url FROM candidates ORDER BY status='approved' DESC,created,id"):
            urls.setdefault(series.url_key(row["url"]), row["id"])
            titles.setdefault(series.title_key(row["title"]), row["id"])
        inserted = 0
        for story in stories:
            if series.matches_published({"title": story.title, "url": story.url}, published):
                continue
            url, title = series.url_key(story.url), series.title_key(story.title)
            existing = urls.get(url) or titles.get(title)
            if existing:
                db.execute("""UPDATE candidates SET title=?,summary=?
                    WHERE id=? AND url=? AND source=? AND status='pending'""",
                    (story.title, story.excerpt, existing, story.url, story.source))
                continue
            identity = sha256(f"{topic_id}:{story.url}".encode()).hexdigest()[:12].upper()
            changed = db.execute("""INSERT INTO candidates(id,title,source,url,summary,created)
                VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                (identity, story.title, story.source, story.url, story.excerpt, story.published))
            inserted += changed.rowcount
            urls[url], titles[title] = identity, identity
    return {"errors": errors, "found": len(stories), "inserted": inserted}


def legacy_preview(topic_id):
    path = workflow.root() / "subscriptions.db"
    if not path.is_file():
        return {"exists": False, "sources": 0, "stories": 0, "owner": None, "feeds": []}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        registered = db.execute("SELECT 1 FROM sqlite_master WHERE name='project_import'").fetchone()
        owner = db.execute("SELECT topic_id FROM project_import").fetchone() if registered else None
        if owner and owner[0] != topic_id:
            return {"exists": True, "sources": 0, "stories": 0, "owner": owner[0], "feeds": []}
        feeds = [dict(row) for row in db.execute("SELECT name,enabled FROM feeds ORDER BY name")]
        return {"exists": True, "sources": len(feeds), "feeds": feeds,
                "stories": db.execute("SELECT COUNT(*) FROM stories").fetchone()[0],
                "owner": owner[0] if owner else None}


def claim_legacy(topic_id):
    """Copy the old subscription snapshot once; keep its original records and URLs."""
    old = workflow.root() / "subscriptions.db"
    if not old.is_file():
        raise ValueError("未找到旧科技订阅账本")
    with ledger(topic_id) as db:
        db.execute("ATTACH DATABASE ? AS legacy", (str(old),))
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS legacy.project_import(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), topic_id INTEGER NOT NULL)""")
        owner = db.execute("SELECT topic_id FROM legacy.project_import").fetchone()
        if owner:
            if owner[0] != topic_id:
                raise sources.FeedConflict("旧订阅账本已由另一项目认领")
            return {"topic_id": topic_id, "imported": False}
        clash = db.execute("""SELECT 1 FROM feeds f JOIN legacy.feeds l
            ON f.name=l.name OR f.url=l.url WHERE f.name<>l.name OR f.url<>l.url LIMIT 1""").fetchone()
        if clash:
            raise sources.FeedConflict("本项目已有同名不同地址或同地址不同名的来源，请先核对")
        db.execute("""INSERT OR IGNORE INTO feeds(name,url,enabled,etag,modified,last_check,last_error)
            SELECT name,url,enabled,etag,modified,last_check,last_error FROM legacy.feeds""")
        db.execute("""INSERT OR IGNORE INTO stories(source,url,title,published,excerpt,first_seen)
            SELECT source,url,title,published,excerpt,first_seen FROM legacy.stories""")
        for row in db.execute("SELECT source,url,title,published,excerpt FROM legacy.stories ORDER BY first_seen,source"):
            identity = sha256(f"{topic_id}:{row['url']}".encode()).hexdigest()[:12].upper()
            db.execute("""INSERT OR IGNORE INTO candidates(id,title,source,url,summary,created)
                VALUES(?,?,?,?,?,?)""", (identity, row["title"], row["source"], row["url"], row["excerpt"], row["published"]))
        db.execute("INSERT INTO legacy.project_import VALUES(1,?)", (topic_id,))
    return {"topic_id": topic_id, "imported": True}


def collaboration_enabled(db, topic_id):
    configured = db.execute("SELECT value FROM project_settings WHERE name='binding'").fetchone()
    if configured:
        binding = json.loads(configured["value"])
        return bool(binding["group"] or binding["repository"])
    from . import github_ops, team
    return ((team.read_team() or {}).get("topic_id") == topic_id
            or (github_ops.snapshot() or {}).get("topic_id") == topic_id)


def snapshot(topic_id, session=None):
    with ledger(topic_id) as db:
        rules = setting(db, "rules")
        binding = setting(db, "binding")
        collaboration = collaboration_enabled(db, topic_id)
        feeds = [dict(row) for row in db.execute(
            "SELECT name,url,enabled,last_check,last_error FROM feeds ORDER BY name")]
        rows = [dict(row) for row in db.execute("SELECT * FROM candidates ORDER BY created DESC,id")]
        policy = setting(db, "policy")
        poll = setting(db, "poll")
        run = setting(db, "run")
        review = {row["candidate_id"]: dict(row) for row in db.execute("SELECT * FROM candidate_workflow")}
        notes = {}
        for code, author, body in db.execute("SELECT candidate_id,author,body FROM handoffs"):
            notes.setdefault(code, {})[author] = body
        for row in rows:
            row["topic_id"] = topic_id
            row["handoffs"] = notes.get(row["id"], {})
    counts = Counter(row["source"] for row in rows)
    for feed in feeds:
        feed["count"] = counts[feed["name"]]
    rows.extend(legacy_approvals(topic_id))
    if session is not None:
        keys = series.published_keys(session, topic_id)
        rows = [row for row in rows if not series.matches_published(row, keys)]
        drafts = dict(session.execute(select(CandidateAnglePlan.candidate_id, CandidateAnglePlan.article_id)
                                      .where(CandidateAnglePlan.topic_id == topic_id)).all())
    else:
        drafts = {}
    enabled = {feed["name"] for feed in feeds if feed["enabled"]}
    unique = []
    titles, urls = set(), set()
    for row in sorted(rows, key=lambda row: (bool(drafts.get(row["id"])), row["status"] == "approved",
                                             row["status"] == "skipped", row["created"]), reverse=True):
        title, url = series.title_key(row["title"]), series.url_key(row["url"])
        if policy["mode"] != "pinned" and (title in titles or (url and url in urls)):
            continue
        unique.append(row)
        titles.add(title)
        urls.add(url)
    rows = unique
    for row in rows:
        row["draft_id"] = drafts.get(row["id"])
        row["source_enabled"] = row["source"] in enabled
        text = (row["title"] + " " + row["summary"]).casefold()
        row["matches"] = [word for word in rules["keywords"] if word.casefold() in text]
        info = review.get(row["id"], {})
        row["selection"] = json.loads(info["classification"]) if info.get("classification") else None
        row["offered_at"] = info.get("offered_at")
        row["draft_requested"] = bool(info.get("draft_requested"))
    if policy["mode"] == "pinned":
        rows = [row for row in rows if row["id"] == policy["candidate_id"]]
    if session is not None:
        from . import project_selection

        rows = project_selection.annotate(session, topic_id, policy, rules, rows)
    else:
        rows.sort(key=lambda row: (len(row["matches"]), row["created"], row["id"]), reverse=True)
    return {"topic_id": topic_id, "feeds": feeds, "candidates": rows, "rules": rules, "binding": binding,
            "collaboration_enabled": collaboration, "policy": policy, "poll": poll, "run": run}


def check_focus(policy, candidate_id):
    if policy["mode"] == "pinned" and policy["candidate_id"] != candidate_id:
        raise CandidateNotApproved("当前仅处理作者指定的选题")



def save_binding(topic_id, binding):
    group, roles, recipient, repo = (binding[key] for key in ("group", "roles", "recipient", "repository"))
    if any((group, roles, recipient)) and (not group or recipient not in roles):
        raise ValueError("请填写 Orca 群名、成员角色，并选择已配置的交接对象")
    if repo and not re.fullmatch(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*", repo):
        raise ValueError("GitHub 仓库请填写 owner/repository")
    return save_setting(topic_id, "binding", binding)


def sync_handoffs(topic_id):
    from . import orca, team
    with ledger(topic_id) as db:
        binding = setting(db, "binding")
        configured = db.execute("SELECT 1 FROM project_settings WHERE name='binding'").fetchone()
    if not binding["recipient"]:
        if not configured and (team.read_team() or {}).get("topic_id") == topic_id:
            team.sync(expected_topic_id=topic_id)
            return snapshot(topic_id)
        raise ValueError("请先配置本项目的协作成员与交接对象")
    staff = team.members(binding["group"], binding["roles"])
    entries = orca.history(staff[binding["recipient"]]["home"])
    notes = team.handoffs(entries, staff, authors=staff)
    with ledger(topic_id) as db:
        if setting(db, "binding") != binding:
            raise ValueError("项目绑定已更新，请重新同步")
        for code, by_author in notes.items():
            db.executemany("""INSERT INTO handoffs(candidate_id,author,body)
                SELECT id,?,? FROM candidates WHERE id=?
                ON CONFLICT(candidate_id,author) DO UPDATE SET body=excluded.body""",
                [(author, body, code) for author, body in by_author.items()])
    return snapshot(topic_id)
