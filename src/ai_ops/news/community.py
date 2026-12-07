"""Author-operated community question desk. Public collection only performs GETs."""

import json
import re
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from enum import Enum
from hashlib import sha256
from urllib.parse import urlsplit

import httpx
import typer


app = typer.Typer(help="Discover community questions and record the author's own replies.")


@app.callback()
def project(ctx: typer.Context, topic_id: int = typer.Option(..., min=1)):
    ctx.obj = topic_id


@contextmanager
def desk(topic):
    from . import project_news

    with project_news.ledger(topic) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS communities(
            name TEXT PRIMARY KEY, homepage TEXT NOT NULL, rules TEXT NOT NULL,
            theme TEXT NOT NULL, keywords TEXT NOT NULL, material TEXT NOT NULL,
            repo TEXT, error TEXT, scanned TEXT);
        CREATE TABLE IF NOT EXISTS questions(
            id TEXT PRIMARY KEY, community TEXT REFERENCES communities(name), theme TEXT NOT NULL,
            title TEXT NOT NULL, url TEXT NOT NULL, observed TEXT NOT NULL, scope TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending');
        CREATE TABLE IF NOT EXISTS recommendations(
            day TEXT, question TEXT UNIQUE REFERENCES questions(id), reason TEXT, material TEXT,
            PRIMARY KEY(day,question));
        CREATE TABLE IF NOT EXISTS interactions(
            question TEXT REFERENCES questions(id), kind TEXT, receipt TEXT, stamp TEXT);
        CREATE TABLE IF NOT EXISTS community_candidates(
            question TEXT REFERENCES questions(id), candidate TEXT REFERENCES candidates(id),
            PRIMARY KEY(question,candidate));
        """)
        db.execute("BEGIN IMMEDIATE")
        yield db


def emit(value):
    typer.echo(json.dumps(value, ensure_ascii=False))


def required(value):
    if not value.strip():
        raise typer.BadParameter("A nonempty value is required")
    return value.strip()


def https(value):
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise typer.BadParameter("Expected an HTTPS URL")
    return value


def now():
    return datetime.now(UTC).isoformat()


@app.command()
def register(ctx: typer.Context, name: str, homepage: str, rules: str, theme: str,
             keywords: str, material: str, github_repo: str = ""):
    """Register a community. Keywords are comma-separated, material names an available case."""
    if github_repo and not re.fullmatch(r"[\w.-]+/[\w.-]+", github_repo, re.ASCII):
        raise typer.BadParameter("Expected owner/repo")
    if not any(word.strip() for word in keywords.split(",")):
        raise typer.BadParameter("Supply at least one keyword")
    with desk(ctx.obj) as db:
        db.execute("""INSERT INTO communities(name,homepage,rules,theme,keywords,material,repo)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET homepage=excluded.homepage,
            rules=excluded.rules,theme=excluded.theme,keywords=excluded.keywords,
            material=excluded.material,repo=excluded.repo""",
            (required(name), https(homepage), required(rules), required(theme), keywords,
             required(material), github_repo or None))


def record(db, community, key, title, url, observed, scope):
    stamp = datetime.fromisoformat(observed)
    if stamp.tzinfo is None:
        raise ValueError("Timestamp requires an offset")
    identity = sha256(key.encode()).hexdigest()[:24]
    inserted = db.execute("""INSERT OR IGNORE INTO questions(id,community,theme,title,url,observed,scope)
        VALUES(?,?,?,?,?,?,?)""", (identity, community["name"], community["theme"], required(title),
                                  url, stamp.astimezone(UTC).isoformat(), required(scope))).rowcount
    return identity, inserted


def community_row(db, name):
    row = db.execute("SELECT * FROM communities WHERE name=?", (name,)).fetchone()
    if row is None:
        raise typer.BadParameter("Unknown community")
    return row


@app.command()
def scan(ctx: typer.Context, name: str):
    """Import the latest open GitHub issues explicitly labeled question."""
    with desk(ctx.obj) as db:
        community = community_row(db, name)
    repo = community["repo"]
    if not repo:
        raise typer.BadParameter("Community has no public repository configured")
    try:
        response = httpx.get(f"https://api.github.com/repos/{repo}/issues",
                             params={"labels": "question", "state": "open", "per_page": 100},
                             timeout=20)
        response.raise_for_status()
        with desk(ctx.obj) as db:
            count = 0
            for issue in response.json():
                if "pull_request" not in issue:
                    url = https(issue["html_url"])
                    _, added = record(db, community, url, issue["title"], url,
                                      issue["created_at"], "public")
                    count += added
            db.execute("UPDATE communities SET error=NULL,scanned=? WHERE name=?", (now(), name))
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        error = f"Public question scan failed: {exc}"
        with desk(ctx.obj) as db:
            db.execute("UPDATE communities SET error=?,scanned=? WHERE name=?", (error, now(), name))
        raise typer.BadParameter(error) from exc
    emit({"added": count})


@app.command()
def manual(ctx: typer.Context, name: str, source_ref: str, summary: str, observed: str, scope: str):
    """Enter a redacted private question, its stable local locator and quotation limits."""
    with desk(ctx.obj) as db:
        identity, _ = record(db, community_row(db, name), name + "/" + required(source_ref),
                             summary, source_ref, observed, scope)
    emit({"question": identity})


@app.command()
def recommend(ctx: typer.Context):
    day = now()[:10]
    with desk(ctx.obj) as db:
        remaining = 3 - db.execute("SELECT count(*) FROM recommendations WHERE day=?", (day,)).fetchone()[0]
        for row in db.execute("""SELECT q.*,c.keywords,c.material FROM questions q
                JOIN communities c ON c.name=q.community WHERE q.state='pending'
                AND NOT EXISTS(SELECT 1 FROM recommendations r WHERE r.question=q.id)
                ORDER BY q.observed DESC,q.id"""):
            if remaining <= 0:
                break
            matches = [s.strip() for s in row["keywords"].split(",")
                       if s.strip() and s.strip().casefold() in row["title"].casefold()]
            if matches:
                db.execute("INSERT INTO recommendations VALUES(?,?,?,?)",
                           (day, row["id"], ", ".join(matches), row["material"]))
                remaining -= 1
        rows = [dict(row) for row in db.execute("""SELECT q.*,r.reason,r.material,c.rules,c.homepage
            FROM recommendations r JOIN questions q ON q.id=r.question
            JOIN communities c ON c.name=q.community WHERE day=? ORDER BY q.observed DESC""", (day,))]
        errors = [dict(row) for row in db.execute("SELECT name,error,scanned FROM communities WHERE error IS NOT NULL")]
    emit({"day": day, "recommendations": rows, "source_errors": errors})


class Action(str, Enum):
    answered = "answered"
    skipped = "skipped"
    follow_up = "follow-up"
    reader_question = "reader-question"
    reader_source = "reader-source"


@app.command()
def log(ctx: typer.Context, question: str, action: Action, receipt: str):
    """Record actual author/reader interactions, with a link or manual receipt."""
    with desk(ctx.obj) as db:
        if not db.execute("SELECT 1 FROM questions WHERE id=?", (question,)).fetchone():
            raise typer.BadParameter("Unknown question")
        event = (question, action.value, required(receipt))
        if db.execute("SELECT 1 FROM interactions WHERE question=? AND kind=? AND receipt=?", event).fetchone():
            return
        db.execute("INSERT INTO interactions VALUES(?,?,?,?)", (*event, now()))
        if action in (Action.answered, Action.skipped, Action.follow_up):
            db.execute("UPDATE questions SET state=? WHERE id=?", (action.value, question))


@app.command()
def propose(ctx: typer.Context, theme: str, title: str):
    """Group questions into a pending project-news topic; retain all source receipts."""
    candidate = sha256(("community/" + theme + "/" + required(title)).encode()).hexdigest()[:12].upper()
    with desk(ctx.obj) as db:
        rows = db.execute("SELECT * FROM questions WHERE theme=? AND state!='skipped' ORDER BY id",
                          (theme,)).fetchall()
        if not rows:
            raise typer.BadParameter("No questions match the theme")
        # Only public material enters a shared topic. Private records remain linked by ID.
        summary = "\n".join(row["title"] if row["scope"] == "public" and row["url"].startswith("https://")
                            else f"Restricted reference {row['id']}" for row in rows)
        url = next((r["url"] for r in rows if r["scope"] == "public" and r["url"].startswith("https://")), "")
        db.execute("""INSERT OR IGNORE INTO candidates(id,title,source,url,summary,created)
            VALUES(?,?,'community',?,?,?)""", (candidate, title, url, summary, now()))
        db.executemany("INSERT OR IGNORE INTO community_candidates VALUES(?,?)",
                       [(row["id"], candidate) for row in rows])
    emit({"candidate": candidate})


@app.command()
def trace(ctx: typer.Context, candidate: str):
    with desk(ctx.obj) as db:
        rows = [dict(r) for r in db.execute("""SELECT q.* FROM questions q JOIN community_candidates c
            ON q.id=c.question WHERE c.candidate=? ORDER BY q.id""", (candidate,))]
        for row in rows:
            row["history"] = [dict(r) for r in db.execute("SELECT kind,stamp,receipt FROM interactions WHERE question=? ORDER BY stamp", (row["id"],))]
    emit(rows)


@app.command()
def weekly(ctx: typer.Context, week_of: str, wechat_new: int | None = typer.Option(None, min=0)):
    """UTC calendar week; unattributed growth is never inferred from community activity."""
    day = date.fromisoformat(week_of)
    monday = day - timedelta(days=day.weekday())
    bounds = (monday.isoformat(), (monday + timedelta(days=7)).isoformat())
    with desk(ctx.obj) as db:
        counts = dict(db.execute("""SELECT kind,count(*) FROM interactions WHERE stamp>=? AND stamp<?
            GROUP BY kind""", bounds))
        sources = [r[0] for r in db.execute("""SELECT receipt FROM interactions WHERE kind='reader-source'
            AND stamp>=? AND stamp<?""", bounds)]
        topics = db.execute("""SELECT count(*) FROM candidates WHERE source='community'
            AND created>=? AND created<?""", bounds).fetchone()[0]
    emit({"week": bounds[0], "answers": counts.get("answered", 0),
          "reader_followups": counts.get("reader-question", 0), "reported_sources": sources,
          "topics": topics, "wechat_new_followers": wechat_new, "unknown_source": None})
