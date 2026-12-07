"""Local durable task contract. Operator-owned bindings are separate from editable documents."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import typer
from pydantic import BaseModel, ConfigDict, Field, model_validator


app = typer.Typer(help="Run versioned workbench SOPs with deployment-owned bot bindings.")


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Step(Contract):
    name: str = Field(min_length=1)
    role: str = Field(min_length=1)
    capability: str = Field(min_length=1)
    channel: str = Field(min_length=1)
    account: str = Field(min_length=1)
    acceptance: str = Field(min_length=1)
    inputs: dict = Field(default_factory=dict)
    budget: int = Field(default=0, ge=0)
    dependencies: list[str] = Field(default_factory=list)


class SOP(Contract):
    steps: list[Step] = Field(min_length=1)

    @model_validator(mode="after")
    def ordered_dependencies(self):
        seen = set()
        for step in self.steps:
            if step.name in seen or not set(step.dependencies) <= seen:
                raise ValueError("Step names must be unique and dependencies must precede them")
            seen.add(step.name)
        return self


class Binding(Contract):
    role: str
    capability: str
    channel: str
    account: str
    bot: str = Field(min_length=1)
    command: list[str] = Field(min_length=1)
    max_budget: int = Field(ge=0)
    external_effect: bool
    timeout: int = Field(default=300, ge=1, le=3600)


class Deployment(Contract):
    bindings: list[Binding]


@contextmanager
def transaction():
    from ..config import settings

    folder = settings.data_dir / "workbench"
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "harness.sqlite3", timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS documents(id TEXT, rev INTEGER, body TEXT NOT NULL,
            PRIMARY KEY(id,rev));
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, goal TEXT, scope TEXT, sop TEXT,
            revision INTEGER, document TEXT, paused INTEGER DEFAULT 0,
            FOREIGN KEY(sop,revision) REFERENCES documents(id,rev));
        CREATE TABLE IF NOT EXISTS steps(run TEXT REFERENCES runs(id), name TEXT, spec TEXT,
            state TEXT DEFAULT 'ready', lease TEXT, expires REAL, bot TEXT, effect INTEGER,
            revision INTEGER, result TEXT, PRIMARY KEY(run,name));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, run TEXT REFERENCES runs(id),
            step TEXT, at REAL, state TEXT, detail TEXT);
        """)
        db.execute("BEGIN IMMEDIATE")
        with db:
            yield db


def output(data):
    typer.echo(json.dumps(data, ensure_ascii=False))


def latest(db, doc):
    row = db.execute("SELECT * FROM documents WHERE id=? ORDER BY rev DESC LIMIT 1", (doc,)).fetchone()
    if not row:
        raise typer.BadParameter("Unknown document")
    return row


@app.command()
def edit(document: str, expected: int, file: Path):
    """Append a JSON document revision with optimistic concurrency (zero creates)."""
    body = json.dumps(json.loads(file.read_text(encoding="utf-8")), ensure_ascii=False)
    with transaction() as db:
        current = db.execute("SELECT max(rev) FROM documents WHERE id=?", (document,)).fetchone()[0] or 0
        if expected != current:
            raise typer.BadParameter("Revision conflict")
        db.execute("INSERT INTO documents VALUES(?,?,?)", (document, expected + 1, body))
    output({"document": document, "version": expected + 1})


def event(db, run, step, state, detail=None):
    db.execute("INSERT INTO events(run,step,at,state,detail) VALUES(?,?,?,?,?)",
               (run, step, time.time(), state, json.dumps(detail)))


@app.command()
def plan(run: str, goal: str, scope: str, sop: str, version: int, document: str):
    """Create a run exactly once from an immutable SOP and an editable input document."""
    with transaction() as db:
        prior = db.execute("SELECT goal,scope,sop,revision,document FROM runs WHERE id=?", (run,)).fetchone()
        identity = (goal, scope, sop, version, document)
        if prior:
            if tuple(prior) != identity:
                raise typer.BadParameter("Run ID already belongs to a different request")
        else:
            latest(db, document)
            row = db.execute("SELECT body FROM documents WHERE id=? AND rev=?", (sop, version)).fetchone()
            if not row:
                raise typer.BadParameter("Unknown SOP revision")
            recipe = SOP.model_validate_json(row[0])
            db.execute("INSERT INTO runs(id,goal,scope,sop,revision,document) VALUES(?,?,?,?,?,?)",
                       (run, *identity))
            db.executemany("INSERT INTO steps(run,name,spec) VALUES(?,?,?)",
                           [(run, s.name, s.model_dump_json()) for s in recipe.steps])
            event(db, run, None, "planned")
    output({"run": run})


def run_row(db, run):
    row = db.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone()
    if not row:
        raise typer.BadParameter("Unknown run")
    return row


def control(run, paused):
    with transaction() as db:
        run_row(db, run)
        db.execute("UPDATE runs SET paused=? WHERE id=?", (paused, run))
        event(db, run, None, "paused" if paused else "resumed")


@app.command()
def pause(run: str):
    """Stop new claims; existing leases can still checkpoint."""
    control(run, True)


@app.command()
def resume(run: str):
    control(run, False)


def binding_for(step, deployment):
    fields = ("role", "capability", "channel", "account")
    matches = [b for b in deployment.bindings if all(getattr(b, f) == getattr(step, f) for f in fields)
               and step.budget <= b.max_budget]
    if len(matches) > 1:
        raise ValueError("Ambiguous deployment binding")
    return next(iter(matches), None)


def acquire(run, deployment):
    with transaction() as db:
        task = run_row(db, run)
        if task["paused"]:
            return None
        doc = latest(db, task["document"])
        content = json.loads(doc["body"])
        if isinstance(content, dict) and content.get("not_before"):
            when = datetime.fromisoformat(content["not_before"])
            if when.tzinfo is None:
                raise typer.BadParameter("not_before requires an offset")
            if when.timestamp() > time.time():
                return None
        for expired in list(db.execute("SELECT * FROM steps WHERE run=? AND state='leased' AND expires<=?",
                                       (run, time.time()))):
            state = "unknown" if expired["effect"] else "ready"
            db.execute("UPDATE steps SET state=?,lease=NULL WHERE run=? AND name=?",
                       (state, run, expired["name"]))
            event(db, run, expired["name"], state, "lease expired")
        done = {r[0] for r in db.execute("SELECT name FROM steps WHERE run=? AND state='done'", (run,))}
        for row in db.execute("SELECT * FROM steps WHERE run=? AND state IN ('ready','blocked') ORDER BY rowid", (run,)):
            step = Step.model_validate_json(row["spec"])
            if not set(step.dependencies) <= done:
                continue
            binding = binding_for(step, deployment)
            if not binding:
                if row["state"] != "blocked":
                    db.execute("UPDATE steps SET state='blocked' WHERE run=? AND name=?", (run, step.name))
                    event(db, run, step.name, "blocked", "missing binding or insufficient budget")
                continue
            token = uuid4().hex
            expires = time.time() + binding.timeout + 15
            db.execute("""UPDATE steps SET state='leased',lease=?,expires=?,bot=?,effect=?,revision=?
                WHERE run=? AND name=?""", (token, expires, binding.bot, binding.external_effect, doc["rev"], run, step.name))
            upstream = {r["name"]: json.loads(r["result"]) for r in db.execute(
                "SELECT name,result FROM steps WHERE run=? AND state='done'", (run,)) if r["name"] in step.dependencies}
            event(db, run, step.name, "leased", {"bot": binding.bot, "document_revision": doc["rev"]})
            payload = {"run": run, "goal": task["goal"], "scope": task["scope"], "sop": task["sop"],
                       "sop_version": task["revision"], "document": doc["id"], "version": doc["rev"],
                       "content": content, "step": step.model_dump(), "upstream": upstream,
                       "bot": binding.bot, "idempotency_key": json.dumps([run, step.name], separators=(",", ":"))}
            return binding, token, payload
    return None


def finish(run, name, token, state, result):
    with transaction() as db:
        changed = db.execute("""UPDATE steps SET state=?,result=?,lease=NULL WHERE run=? AND name=?
            AND state='leased' AND lease=? AND expires>?""",
            (state, json.dumps(result), run, name, token, time.time())).rowcount
        if not changed:
            raise typer.BadParameter("Lease no longer owns this step")
        event(db, run, name, state, result)


@app.command()
def work(run: str, deployment: Path):
    """Claim and checkpoint one runnable step. Suitable for a scheduled background worker."""
    claimed = acquire(run, Deployment.model_validate_json(deployment.read_text(encoding="utf-8")))
    if not claimed:
        output({"run": run, "claimed": False})
        return
    binding, token, payload = claimed
    name = payload["step"]["name"]
    try:
        proc = subprocess.run(binding.command, input=json.dumps(payload), capture_output=True,
                              text=True, encoding="utf-8", timeout=binding.timeout, check=True)
        result = json.loads(proc.stdout)
        if not isinstance(result, dict) or not isinstance(result.get("receipt"), str) or not result["receipt"].strip():
            raise ValueError("Missing adapter receipt")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        state = "unknown" if binding.external_effect else "failed"
        finish(run, name, token, state, {"error": type(exc).__name__})
        output({"run": run, "step": name, "state": state, "error": type(exc).__name__})
        raise typer.Exit(1) from exc
    finish(run, name, token, "done", result)
    output({"run": run, "step": name, "state": "done", "result": result})


@app.command()
def reconcile(run: str, step: str, evidence: str, delivered: bool = typer.Option(..., "--delivered/--absent")):
    """Record an operator's independent delivery check before allowing any retry."""
    if not evidence.strip():
        raise typer.BadParameter("Receipt or verified absence is required")
    with transaction() as db:
        state = "done" if delivered else "ready"
        result = {"receipt": evidence, "delivered": delivered}
        changed = db.execute("""UPDATE steps SET state=?,result=?,lease=NULL WHERE run=? AND name=?
            AND state IN ('unknown','failed')""", (state, json.dumps(result), run, step)).rowcount
        if not changed:
            raise typer.BadParameter("Step is not awaiting reconciliation")
        event(db, run, step, state, result)


@app.command("read")
def read_run(run: str):
    """Read/replay the durable workbench record without executing actions."""
    with transaction() as db:
        row = dict(run_row(db, run))
        doc = latest(db, row["document"])
        row["latest_document"] = {"id": doc["id"], "version": doc["rev"], "content": json.loads(doc["body"])}
        row["steps"] = []
        for s in db.execute("SELECT name,state,spec,revision,bot,result FROM steps WHERE run=? ORDER BY rowid", (run,)):
            item = dict(s)
            item["spec"] = json.loads(item["spec"])
            item["result"] = json.loads(item["result"]) if item["result"] else None
            row["steps"].append(item)
        row["events"] = [{**dict(e), "detail": json.loads(e["detail"])} for e in db.execute(
            "SELECT id,step,at,state,detail FROM events WHERE run=? ORDER BY id", (run,))]
    output(row)


@app.command("document")
def read_document(document: str, version: int | None = None):
    """Read an exact revision or the current document."""
    with transaction() as db:
        row = latest(db, document) if version is None else db.execute(
            "SELECT * FROM documents WHERE id=? AND rev=?", (document, version)).fetchone()
        if not row:
            raise typer.BadParameter("Unknown revision")
        output({"document": row["id"], "version": row["rev"], "content": json.loads(row["body"])})
