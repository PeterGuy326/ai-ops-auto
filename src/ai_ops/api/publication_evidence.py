"""Show receipts, human observations and durable collection windows together."""

from typing import Annotated, Literal
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.models import (
    Article,
    Metrics,
    MetricsCollectionTask,
    PublicationObservation,
    PublishJob,
)
from ..content.manager import receipt_visibility
from ..publishers.wechat_evidence import public_article_url, receipt_id, redact_credentials
from ..agent_contract.digest import canonical_sha256
from ..news.project_news import add_manual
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


Counter = Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]


class DashboardCounts(BaseModel):
    checked_at: AwareDatetime
    post_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    evidence: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    views: Counter
    likes: Counter | None = None
    comments: Counter | None = None
    shares: Counter | None = None


@router.post("/jobs/{job_id}/dashboard-counts")
def save_dashboard_counts(job_id: int, data: DashboardCounts, db: DB):
    job = job_or_404(db, job_id)
    visibility = receipt_visibility(job)
    if visibility != "public" and (job.status != "success" or visibility in {"draft", "rejected", "in_review"}):
        raise HTTPException(409, "请先核实并登记该作品的公开状态")
    post_id = job.platform_post_id or next((
        note.post_id for note in job.observations if note.visibility == "public" and note.post_id
    ), None)
    if not post_id or data.post_id != post_id:
        raise HTTPException(409, "请先核对作品 ID，使其与平台回执或人工公开记录一致")
    checked = data.checked_at.astimezone(UTC).replace(tzinfo=None)
    if checked > datetime.now(UTC).replace(tzinfo=None) or (job.finished_at and checked < job.finished_at):
        raise HTTPException(422, "查看时间必须在任务结束后且不能晚于当前时间")
    key = canonical_sha256({"job": job_id, "post_id": post_id, "checked": checked.isoformat()})
    raw = {"source": "creator_dashboard", "post_id": post_id, "evidence": data.evidence}
    counts = data.model_dump(include={"views", "likes", "comments", "shares"})
    saved = db.scalar(select(Metrics).where(Metrics.creator_observation_key == key))
    if saved is None:
        try:
            with db.begin_nested():
                saved = Metrics(job_id=job_id, collected_at=checked, source="dashboard",
                                creator_observation_key=key, raw=raw, **counts)
                db.add(saved)
                db.flush()
        except IntegrityError:
            saved = db.scalar(select(Metrics).where(Metrics.creator_observation_key == key))
            if saved is None:
                raise
    if saved.raw != raw or any(getattr(saved, k) != v for k, v in counts.items()):
        raise HTTPException(409, "该作品同一查看时间已登记其他数值或依据，请核对原始记录")
    return {"id": saved.id}


@router.post("/jobs/{job_id}/observations")
def add_observation(job_id: int, data: Observation, db: DB):
    job = job_or_404(db, job_id)
    if job.platform == "wechat_mp":
        evidence = redact_credentials(data.evidence)
        url = public_article_url(data.url)
        if data.url and not url:
            raise HTTPException(422, "公众号证据需要公开文章链接")
        if data.visibility == "public" and not url:
            raise HTTPException(422, "确认公众号已发表需要公开文章链接")
        post_id = receipt_id(data.post_id)
        if data.post_id and not post_id:
            raise HTTPException(422, "公众号文章 ID 无效")
        # Keep the original draft receipt intact. A separately confirmed public
        # observation can have a different ID and is deduplicated under the job lock.
        db.execute(update(PublishJob).where(PublishJob.id == job_id).values(id=PublishJob.id))
        existing = db.scalar(select(PublicationObservation).where(
            PublicationObservation.job_id == job_id, PublicationObservation.visibility == data.visibility,
            PublicationObservation.url == url, PublicationObservation.post_id == post_id,
            PublicationObservation.evidence == evidence,
        ).order_by(PublicationObservation.id.desc()))
        if existing:
            return {"id": existing.id}
        note = PublicationObservation(job_id=job_id, visibility=data.visibility, url=url,
                                      post_id=post_id, evidence=evidence)
        db.add(note)
        db.flush()
        return {"id": note.id}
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
        **({"draft_verification": {key: report[key] for key in (
            "assets_expected", "images_expected", "images_uploaded", "images_read_back", "cover_match",
            "title_match", "digest_match", "body_match", "image_match",
        ) if key in report}} if job.platform == "wechat_mp" else {}),
        "error": job.error,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "outcome_uncertain": bool(report.get("outcome_uncertain")),
        "windows": sorted(windows.values(), key=lambda x: x["seconds"]),
        "observed_metrics": [
            {"id": m.id, "collected_at": m.collected_at, "source": m.source,
             "post_id": (m.raw or {}).get("post_id"), "evidence": (m.raw or {}).get("evidence"),
             "period": (m.raw or {}).get("reporting_period"),
             **{k: getattr(m, k) for k in ("views", "likes", "comments", "shares")}}
            for m in db.scalars(select(Metrics).where(Metrics.job_id == job_id,
                Metrics.source.in_(("manual", "dashboard"))).order_by(Metrics.collected_at.desc(), Metrics.id.desc()))
        ],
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
def comparison(job_id: int, db: DB, seconds: int = 86400, reference: int | None = None):
    if seconds not in DEFAULT_INTERVALS_SECONDS:
        raise HTTPException(422, "请选择 1 小时、24 小时或 7 天窗口")
    job = job_or_404(db, job_id)
    topic_id = db.get(Article, job.article_id).topic_id
    report = {"topic_id": topic_id, "seconds": seconds, "options": []}
    window_samples = (
        select(PublishJob.id.label("job"), Metrics.id.label("metric"), func.row_number().over(
            partition_by=PublishJob.id, order_by=(
                case((Metrics.collection_task_id.is_not(None), 0), else_=1), Metrics.collected_at, Metrics.id
            )).label("rank"))
        .join(Article, Article.id == PublishJob.article_id)
        .join(MetricsCollectionTask, MetricsCollectionTask.job_id == PublishJob.id)
        .join(Metrics, and_(Metrics.job_id == PublishJob.id, or_(
            and_(Metrics.collection_task_id == MetricsCollectionTask.id, MetricsCollectionTask.status == "succeeded"),
            and_(Metrics.source == "dashboard",
                 Metrics.raw["post_id"].as_string() == PublishJob.platform_post_id,
                 Metrics.collected_at >= MetricsCollectionTask.due_at,
                 Metrics.collected_at < MetricsCollectionTask.collection_deadline_at),
        )))
        .where(
            PublishJob.account_id == job.account_id,
            PublishJob.platform == job.platform,
            Article.topic_id == topic_id,
            PublishJob.status == "success",
            PublishJob.platform_post_id.is_not(None),
            PublishJob.platform_post_id != "",
            MetricsCollectionTask.window_seconds == seconds,
        )
    ).subquery()
    evidence_query = (select(PublishJob, Article, Metrics)
                      .join(Article, Article.id == PublishJob.article_id)
                      .join(window_samples, window_samples.c.job == PublishJob.id)
                      .join(Metrics, Metrics.id == window_samples.c.metric).where(window_samples.c.rank == 1))
    current = db.execute(evidence_query.where(PublishJob.id == job_id)).first()
    if not current or not job.finished_at:
        return {**report, "reason": "样本不足。本稿尚无该窗口的作品回执和采集证据。"}
    options = db.execute(
        evidence_query.where(
            PublishJob.article_id != job.article_id,
            PublishJob.platform_post_id != job.platform_post_id,
            PublishJob.finished_at.is_not(None),
        )
        .order_by(PublishJob.finished_at.desc(), PublishJob.id.desc())
    ).all()
    report["options"] = [{"job": j.id, "article": a.id, "title": a.title, "post_id": j.platform_post_id}
                         for j, a, _ in options]
    if reference is None:
        previous = next((row for row in options if row[0].finished_at < job.finished_at),
                        options[0] if options else None)
    else:
        previous = next((row for row in options if row[0].id == reference), None)
    if not previous:
        return {**report, "reason": "样本不足。请选择本项目内同账号、同平台、同窗口且已有采集证据的另一篇作品。"}
    entries = [
        {
            "job": j.id,
            "article": a.id,
            "title": a.title,
            "post_id": j.platform_post_id,
            "platform_url": j.platform_url,
            "platform": j.platform,
            "account_id": j.account_id,
            "publisher": j.publisher_kind,
            "source": m.source,
            "metric_id": m.id,
            "collected_at": m.collected_at.isoformat(),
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
    digest = canonical_sha256({"entries": entries, "seconds": seconds, "hypothesis": hypothesis})
    return {**report, "entries": entries, "hypothesis": hypothesis, "digest": digest}


class ComparisonSelection(BaseModel):
    reference: int
    seconds: int
    digest: str = Field(pattern="^[0-9a-f]{64}$")


@router.post("/jobs/{job_id}/comparison/candidate")
def save_comparison_candidate(job_id: int, data: ComparisonSelection, db: DB):
    report = comparison(job_id, db, data.seconds, data.reference)
    if report.get("digest") != data.digest:
        raise HTTPException(409, "比较证据已变化或不足，请刷新后重新核对")
    first, second = report["entries"]
    key = canonical_sha256({"topic": report["topic_id"], "platform": first["platform"],
                            "account": first["account_id"], "works": sorted([first["post_id"], second["post_id"]]),
                            "seconds": data.seconds})
    lines = [f"同账号 #{first['account_id']} · {first['platform']} · {data.seconds // 3600} 小时观察窗口"]
    for item in report["entries"]:
        counts = "，".join(f"{label} {item[key] if item[key] is not None else '未提供'}"
                          for key, label in (("views", "阅读"), ("likes", "点赞"),
                                             ("comments", "评论"), ("shares", "分享")))
        lines.append(f"《{item['title']}》 稿件 #{item['article']} / 任务 #{item['job']} / 作品 {item['post_id']}"
                     f"：{counts}。"
                     f"来源 {item['publisher'] or item['platform']} / {item['source']}，"
                     f"采集 {item['collected_at']} UTC，指标 #{item['metric_id']}。")
    return add_manual(report["topic_id"], report["hypothesis"], "\n".join(lines),
                      identity="review-" + key, source="作品复盘")
