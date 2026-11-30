"""Show receipts, human observations and durable collection windows together."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.models import (
    Article,
    Metrics,
    MetricsCollectionTask,
    PublicationObservation,
    PublishJob,
)
from ..content.manager import receipt_visibility
from ..scheduler.metrics import DEFAULT_INTERVALS_SECONDS
from .auth import require_api_key
from .dependencies import get_session

router = APIRouter(dependencies=[Depends(require_api_key)])
DB = Annotated[Session, Depends(get_session)]


class Observation(BaseModel):
    visibility: Literal["draft", "in_review", "public", "rejected", "unconfirmed"]
    evidence: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    post_id: str | None = Field(default=None, min_length=1, max_length=128)
    url: str | None = Field(default=None, max_length=512)


def job_or_404(db, job_id):
    job = db.get(PublishJob, job_id)
    if job is None:
        raise HTTPException(404, "发布任务不存在")
    return job


@router.post("/jobs/{job_id}/observations")
def add_observation(job_id: int, data: Observation, db: DB):
    job = job_or_404(db, job_id)
    if data.url:
        try:
            url = urlsplit(data.url)
            valid = url.scheme == "https" and url.hostname and not url.username and not url.password
        except ValueError:
            valid = False
        if not valid:
            raise HTTPException(422, "请输入完整的 HTTPS 作品链接")
    if data.post_id and job.platform_post_id and data.post_id != job.platform_post_id:
        raise HTTPException(409, "人工记录中的作品 ID 与平台回执不同")
    if data.visibility == "public" and not (
        data.post_id or data.url or job.platform_post_id or job.platform_url
    ):
        raise HTTPException(422, "确认已公开需要作品 ID 或公开链接")
    note = PublicationObservation(job_id=job_id, **data.model_dump())
    db.add(note)
    db.flush()
    return {"id": note.id}


@router.get("/jobs/{job_id}/evidence")
def evidence(job_id: int, db: DB):
    job = job_or_404(db, job_id)
    notes = job.observations
    report = job.raw_response or {}
    visibility = receipt_visibility(job)
    windows = {
        seconds: {"seconds": seconds, "status": "missing", "reason": "尚无采集任务", "counts": None}
        for seconds in DEFAULT_INTERVALS_SECONDS
    }
    tasks = db.execute(
        select(MetricsCollectionTask, Metrics)
        .outerjoin(Metrics, Metrics.collection_task_id == MetricsCollectionTask.id)
        .where(MetricsCollectionTask.job_id == job_id)
    )
    for task, snapshot in tasks:
        windows[task.window_seconds] = {
            "seconds": task.window_seconds,
            "status": task.status,
            "due_at": task.due_at,
            "collected_at": snapshot.collected_at if snapshot else None,
            "source": snapshot.source if snapshot else None,
            "publisher": job.publisher_kind or None,
            "reason": task.last_error,
            "counts": {k: getattr(snapshot, k) for k in ("views", "likes", "comments", "shares")}
            if snapshot is not None
            else None,
        }
    return {
        "visibility": visibility,
        "account_id": job.account_id,
        "platform": job.platform,
        "post_id": job.platform_post_id,
        "url": job.platform_url,
        "receipt_stage": report.get("stage"),
        "error": job.error,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "outcome_uncertain": bool(report.get("outcome_uncertain")),
        "windows": sorted(windows.values(), key=lambda x: x["seconds"]),
        "observations": [
            {
                "id": n.id,
                "visibility": n.visibility,
                "evidence": n.evidence,
                "post_id": n.post_id,
                "url": n.url,
                "checked_at": n.checked_at,
            }
            for n in notes
        ],
    }


@router.get("/jobs/{job_id}/comparison")
def comparison(job_id: int, db: DB, seconds: int = 86400):
    if seconds not in DEFAULT_INTERVALS_SECONDS:
        raise HTTPException(422, "请选择 1 小时、24 小时或 7 天窗口")
    job = job_or_404(db, job_id)
    evidence_query = (
        select(PublishJob, Article, Metrics)
        .join(Article, Article.id == PublishJob.article_id)
        .join(MetricsCollectionTask, MetricsCollectionTask.job_id == PublishJob.id)
        .join(Metrics, Metrics.collection_task_id == MetricsCollectionTask.id)
        .where(
            PublishJob.account_id == job.account_id,
            PublishJob.platform == job.platform,
            PublishJob.status == "success",
            PublishJob.platform_post_id.is_not(None),
            MetricsCollectionTask.status == "succeeded",
            MetricsCollectionTask.window_seconds == seconds,
        )
    )
    current = db.execute(evidence_query.where(PublishJob.id == job_id)).first()
    if not current or not job.finished_at:
        return {"reason": "本稿尚无该窗口的作品回执和采集证据"}
    previous = db.execute(
        evidence_query.where(
            PublishJob.article_id != job.article_id,
            PublishJob.platform_post_id != job.platform_post_id,
            PublishJob.finished_at < job.finished_at,
        )
        .order_by(PublishJob.finished_at.desc(), PublishJob.id.desc())
        .limit(1)
    ).first()
    if not previous:
        return {"reason": "该账号尚无另一篇同平台、同窗口的已采集稿件"}
    entries = [
        {
            "job": j.id,
            "article": a.id,
            "title": a.title,
            "post_id": j.platform_post_id,
            "views": m.views,
            "comments": m.comments,
            "likes": m.likes,
            "shares": m.shares,
        }
        for j, a, m in (current, previous)
    ]
    leader = max(entries, key=lambda item: item["views"])
    hypothesis = (
        f"围绕《{leader['title']}》再写一篇回答读者具体问题的续稿，下次在相同窗口比较阅读量。"
        if entries[0]["views"] != entries[1]["views"]
        else "两篇稿件阅读量相同。下一篇沿用同一选题，只改开头，再对比同窗阅读量。"
    )
    return {"entries": entries, "hypothesis": hypothesis}
