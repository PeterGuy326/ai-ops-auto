"""Operator view of the subscription ledger, approvals and local draft packages."""

from collections import Counter
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ..config import settings
from ..core.db import session_scope
from ..core.models import Account, Article
from . import editorial, workflow
from .sources import Story, ledger
from .style import read_style


def period_start(days: int, now: datetime):
    tz = ZoneInfo(settings.scheduler_timezone)
    first = now.astimezone(tz).date() - timedelta(days=days - 1)
    return datetime.combine(first, time.min, tzinfo=tz)


def snapshot(days: int = 7):
    now = datetime.now(UTC)
    since = period_start(days, now)
    first, tz = since.date(), since.tzinfo
    directory = workflow.root()
    with ledger(directory) as db:
        feeds = [
            dict(r)
            for r in db.execute(
                "SELECT name,url,enabled,last_check,last_error FROM feeds ORDER BY name"
            )
        ]
        rows = db.execute(
            "SELECT * FROM stories WHERE published BETWEEN ? AND ? ORDER BY first_seen,source",
            (since.astimezone(UTC).isoformat(), now.isoformat()),
        ).fetchall()
    stories = {}
    for row in rows:
        story = Story(**dict(row))
        stories.setdefault(story.url, story)
    counts = Counter(story.source for story in stories.values())
    for feed in feeds:
        feed["count"] = counts[feed["name"]]
    pending, packages = [], []
    for path in directory.glob("*/proposal.json"):
        if (path.parent / "manifest.json").exists():
            continue
        p = workflow.load(path)
        if p["status"] == "skipped":
            continue
        failure = path.parent / "failure.json"
        pending.append(
            {
                "code": p["code"],
                "title": p["story"]["title"],
                "status": p["status"],
                "url": p["story"]["url"],
                "topic_id": p.get("topic_id"),
                "approval_location": f"「{p['bot']}」Home"
                if p.get("route") == "bot" and p.get("bot")
                else "原送审会话",
                "created": p["created_at"],
                "error": p.get("error")
                or (workflow.load(failure)["error"] if failure.exists() else None),
            }
        )
    with session_scope() as session:
        account_health = Counter(session.scalars(select(Account.health)).all())
        for path in directory.glob("*/manifest.json"):
            item = workflow.load(path)
            if datetime.fromisoformat(item["finished"]) < since:
                continue
            article = session.get(Article, item["drafts"]["wechat"])
            packages.append(
                {
                    "title": article.title
                    if article
                    else workflow.load(path.parent / "story.json")["story"]["title"],
                    "drafts": item["drafts"],
                    "finished": item["finished"],
                    "published": item["published"],
                    "decided_at": item.get("approval", {}).get("decided_at"),
                    "started": item["started"],
                    "processing_seconds": item["processing_seconds"],
                    "within_2h": item["within_2h_of_source"],
                    "notice_status": item.get("draft_notice", {}).get("status"),
                    "code": item.get("approval", {}).get("code"),
                }
            )
    packages.sort(key=lambda p: p["finished"], reverse=True)
    binding_path = directory / "notification.json"
    binding = workflow.load(binding_path) if binding_path.exists() else {}
    profile = read_style(settings.tech_news_style)
    pending_path = directory / "style-pending.json"
    pending_style = workflow.load(pending_path) if pending_path.exists() else {}
    results = editorial.performance(days, since=since)
    return {
        "start": first.isoformat(),
        "end": now.astimezone(tz).date().isoformat(),
        "timezone": str(tz),
        "feeds": feeds,
        "story_count": len(stories),
        "stories": [
            s.summary(now)
            for s in sorted(stories.values(), key=lambda s: s.published, reverse=True)[:50]
        ],
        "pending": sorted(pending, key=lambda p: p["created"], reverse=True),
        "packages": packages,
        "style": profile["name"],
        "style_modes": profile["modes"],
        "style_pending": pending_style.get("requested_name")
        if pending_style.get("status") == "待确认"
        else None,
        "bound_chat": binding.get("chat"),
        "notification_bot": binding.get("bot"),
        "default_project": workflow.default_project(),
        "accounts": dict(account_health),
        "performance": results,
    }
