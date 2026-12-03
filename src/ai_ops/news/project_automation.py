"""Project-local polling and Orca's conditional automation entry points."""

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from ..core.models import CandidateAnglePlan
from . import orca, project_drafts, project_news, project_selection


def report(topic_id, name, status, **details):
    return project_news.save_setting(topic_id, name, {
        "at": datetime.now(UTC).isoformat(), "status": status, **details,
    })


def next_action(db, topic_id, view):
    if view["policy"]["mode"] != "autonomous":
        return None
    finished = set(db.scalars(select(CandidateAnglePlan.candidate_id).where(
        CandidateAnglePlan.topic_id == topic_id, CandidateAnglePlan.article_id.is_not(None),
    )))
    now = datetime.now(UTC).isoformat()
    with project_news.ledger(topic_id) as ledger:
        waiting = {row[0] for row in ledger.execute("""
            SELECT candidate_id FROM candidate_workflow
            WHERE draft_requested=1 AND (retry_at IS NULL OR retry_at<=?)""", (now,))}
    for row in view["candidates"]:
        if (row["status"] == "approved" and row["id"] in waiting - finished
                and row["source_enabled"] and (row["selection"] or {}).get("eligible")):
            return "draft", row["id"]
    for row in view["candidates"]:
        if row["recommended"] and row["id"] not in finished and not row["offered_at"]:
            return "review", row["id"]
    return None


async def due(db, topic_id):
    with project_news.ledger(topic_id) as ledger:
        if project_news.setting(ledger, "policy")["mode"] != "autonomous":
            return report(topic_id, "poll", "paused", due=False)
    try:
        scan = await project_news.scan(topic_id, session=db)
        view = project_news.snapshot(topic_id, db)
        if view["policy"]["mode"] == "autonomous":
            await project_selection.assess(db, topic_id, view)
        view = project_news.snapshot(topic_id, db)
        action = next_action(db, topic_id, view)
    except Exception as exc:
        return report(topic_id, "poll", "error", due=False, error=type(exc).__name__)
    if action:
        return report(topic_id, "poll", "actionable", due=True, candidate_id=action[1], errors=scan["errors"])
    if scan["errors"]:
        return report(topic_id, "poll", "degraded", due=False, errors=scan["errors"])
    has_review = any(row["recommended"] and row["offered_at"] for row in view["candidates"])
    return report(topic_id, "poll", "waiting_review" if has_review else "empty", due=False,
                  **({} if has_review else {"message": project_selection.NO_CANDIDATE}))


async def run(db, topic_id):
    view = project_news.snapshot(topic_id, db)
    action = next_action(db, topic_id, view)
    if action is None:
        return report(topic_id, "run", "idle")
    kind, candidate_id = action
    if kind == "review":
        with project_news.ledger(topic_id) as ledger:
            ledger.execute("BEGIN IMMEDIATE")
            if project_news.setting(ledger, "policy")["mode"] != "autonomous":
                return {"status": "paused"}
            row = next(row for row in view["candidates"] if row["id"] == candidate_id)
            changed = ledger.execute("""
                UPDATE candidate_workflow SET offered_at=?
                WHERE candidate_id=? AND offered_at IS NULL AND classification=?
                AND EXISTS (SELECT 1 FROM candidates WHERE id=? AND status='pending'
                    AND title=? AND url=? AND summary=?)""",
                (datetime.now(UTC).isoformat(), candidate_id,
                 json.dumps(row["selection"], ensure_ascii=False),
                 candidate_id, row["title"], row["url"], row["summary"]))
        return report(topic_id, "run", "review" if changed.rowcount else "idle", candidate_id=candidate_id)
    try:
        article_id = await project_drafts.quick_draft(db, topic_id, candidate_id, queued=True)
    except Exception as exc:
        retry_at = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
        with project_news.ledger(topic_id) as ledger:
            ledger.execute("UPDATE candidate_workflow SET retry_at=? WHERE candidate_id=?", (retry_at, candidate_id))
        return report(topic_id, "run", "error", candidate_id=candidate_id, error=type(exc).__name__)
    return report(topic_id, "run", "draft", candidate_id=candidate_id, article_id=article_id)


def orca_status(automation_id):
    if not automation_id:
        return {"state": "unbound"}
    try:
        spec = orca.call("automations", "show", "--id", automation_id)["automation"]
        runs = orca.call("automations", "runs", "--id", automation_id, "--limit", "1")["runs"]
    except orca.OrcaUnavailable:
        return {"state": "unavailable"}
    last = runs[0] if runs else {}
    next_run = spec.get("nextRunAt") if spec["enabled"] else None
    overdue = isinstance(next_run, (int, float)) and datetime.now(UTC).timestamp() * 1000 > next_run + 120_000
    return {"state": "enabled" if spec["enabled"] else "disabled", "agent": spec.get("agentId"),
            "workspace": (spec.get("workspaceId") or "").partition("::")[2] or spec.get("runContext", {}).get("path"),
            "schedule": spec.get("rrule"), "next": next_run, "overdue": overdue,
            "last": last.get("completedAt") or last.get("finishedAt") or last.get("startedAt"),
            "last_status": last.get("status") or last.get("state")}
