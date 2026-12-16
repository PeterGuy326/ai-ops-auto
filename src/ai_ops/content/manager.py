"""内容（主题 + 文章 + 物料）管理。"""
from __future__ import annotations

from urllib.parse import urlsplit

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from ..core.enums import ArticleStatus
from ..core.models import Account, Article, ArticleEditorial, Asset, PublicationPlan, PublishJob, Topic
from ..core.schemas import (
    ArticleIn,
    ArticleOut,
    AssetRef,
    DraftEdit,
    TopicIn,
    TopicOut,
    TopicStats,
    TopicUpdate,
)


def create_topic(session: Session, data: TopicIn) -> TopicOut:
    t = Topic(**data.model_dump())
    session.add(t)
    session.flush()
    return TopicOut(
        id=t.id,
        heat_score=t.heat_score,
        created_at=t.created_at,
        **data.model_dump(),
    )


def update_topic(session: Session, topic_id: int, patch: TopicUpdate) -> TopicOut:
    t = session.get(Topic, topic_id)
    if t is None:
        raise ValueError(f"topic {topic_id} not found")
    data = patch.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(t, k, v)
    session.flush()
    return TopicOut(
        id=t.id,
        name=t.name,
        category=t.category,
        keywords=t.keywords,
        persona=t.persona,
        target_platforms=t.target_platforms,
        notes=t.notes,
        heat_score=t.heat_score,
        created_at=t.created_at,
    )


def list_topics(session: Session) -> list[TopicOut]:
    return [
        TopicOut(
            id=t.id,
            name=t.name,
            category=t.category,
            keywords=t.keywords,
            persona=t.persona,
            target_platforms=t.target_platforms,
            notes=t.notes,
            heat_score=t.heat_score,
            created_at=t.created_at,
        )
        for t in session.query(Topic).all()
    ]


def list_topic_stats(session: Session) -> list[TopicStats]:
    """带账号 / 文章统计的 topic 列表（GET /topics 用）。

    用两次 group-by 聚合而非每行 N+1 查询，列表页 O(1) 次 IO。
    """
    acct_counts = dict(
        session.execute(
            select(Account.topic_id, func.count(Account.id))
            .where(Account.topic_id.isnot(None))
            .group_by(Account.topic_id)
        ).all()
    )
    art_counts = dict(
        session.execute(
            select(Article.topic_id, func.count(Article.id))
            .group_by(Article.topic_id)
        ).all()
    )
    return [
        TopicStats(
            id=t.id,
            name=t.name,
            category=t.category,
            keywords=t.keywords or [],
            target_platforms=t.target_platforms or [],
            heat_score=t.heat_score,
            notes=t.notes,
            account_count=int(acct_counts.get(t.id, 0)),
            article_count=int(art_counts.get(t.id, 0)),
            created_at=t.created_at,
        )
        for t in session.query(Topic).order_by(Topic.id.asc()).all()
    ]


def list_articles(
    session: Session, limit: int = 100, topic_id: int | None = None, before_id: int | None = None
) -> list[ArticleOut]:
    q = session.query(Article).options(selectinload(Article.jobs).selectinload(PublishJob.observations),
                                       selectinload(Article.assets))
    if before_id is not None:
        q = q.filter(Article.id < before_id)
    if topic_id is not None:
        q = q.filter(Article.topic_id == topic_id)
    return [
        _to_article_out(a)
        for a in q.order_by(Article.id.desc()).limit(limit).all()
    ]


def create_article(session: Session, data: ArticleIn) -> ArticleOut:
    a = Article(status=ArticleStatus.DRAFT, **data.model_dump())
    session.add(a)
    session.flush()
    return _to_article_out(a)


def get_article(session: Session, article_id: int) -> ArticleOut:
    article = session.get(Article, article_id)
    if article is None:
        raise LookupError("稿件不存在")
    return _to_article_out(article)


def edit_draft(session: Session, article_id: int, edit: DraftEdit) -> ArticleOut:
    from ..core.time import as_utc_naive

    art = session.get(Article, article_id)
    history = session.get(ArticleEditorial, article_id)
    state = history.record if history else {}
    original = {"title": art.title, "body": art.body} if art and not state.get("parent") else None
    result = session.execute(
        update(Article)
        .where(
            Article.id == article_id,
            Article.status == ArticleStatus.DRAFT,
            Article.updated_at == as_utc_naive(edit.updated_at),
        )
        .values(title=edit.title, body=edit.body)
    )
    article = get_article(session, article_id)
    if result.rowcount != 1:
        raise ValueError("稿件已被修改或已进入审核流程，请重新载入后查看")
    if original and "original" not in state:
        session.merge(ArticleEditorial(article_id=article_id, record={**state, "original": original}))
    if is_personal_edition(session, article_id):
        cancel_editorial_plans(session, article_id)
    return article


def is_personal_edition(session: Session, article_id: int) -> bool:
    row = session.get(ArticleEditorial, article_id)
    return bool(row and row.record.get("parent"))


def cancel_editorial_plans(session: Session, article_id: int) -> None:
    session.execute(update(PublicationPlan).where(
        PublicationPlan.article_id == article_id,
        PublicationPlan.state.in_(("draft", "approval_pending", "approved")),
    ).values(state="cancelled"))


def transition_status(session: Session, article_id: int, target: ArticleStatus) -> ArticleOut:
    a = session.get(Article, article_id)
    if a is None:
        raise ValueError(f"article {article_id} not found")
    if not _can_transition(a.status, target):
        raise ValueError(f"非法状态转换 {a.status} → {target}")
    if a.status == ArticleStatus.DRAFT and target == ArticleStatus.READY:
        from .distributor import approve

        return _to_article_out(approve(session, article_id))
    a.status = target
    session.flush()
    return _to_article_out(a)


def attach_asset(session: Session, article_id: int, asset: AssetRef) -> AssetRef:
    obj = Asset(
        article_id=article_id,
        asset_type=asset.asset_type,
        source=asset.meta.get("source", "user_upload"),
        local_path=asset.local_path,
        meta=asset.meta,
    )
    session.add(obj)
    session.flush()
    return AssetRef(id=obj.id, asset_type=obj.asset_type, local_path=obj.local_path, meta=obj.meta)


# ---------------- 内部 ----------------

_ALLOWED_TRANSITIONS: dict[ArticleStatus, set[ArticleStatus]] = {
    ArticleStatus.DRAFT: {ArticleStatus.READY},
    ArticleStatus.READY: {ArticleStatus.SCHEDULED, ArticleStatus.DRAFT},
    ArticleStatus.SCHEDULED: {ArticleStatus.PUBLISHING, ArticleStatus.READY},
    ArticleStatus.PUBLISHING: {ArticleStatus.PUBLISHED, ArticleStatus.FAILED},
    ArticleStatus.FAILED: {ArticleStatus.SCHEDULED, ArticleStatus.DEAD},
    ArticleStatus.PUBLISHED: set(),
    ArticleStatus.DEAD: set(),
}


def _can_transition(src: ArticleStatus, dst: ArticleStatus) -> bool:
    return dst in _ALLOWED_TRANSITIONS.get(src, set())


def receipt_visibility(job: PublishJob) -> str:
    if job.observations:
        return job.observations[0].visibility
    raw = job.raw_response or {}
    if raw.get("backfill") and job.status == "success" and (job.platform_post_id or job.platform_url):
        return "public"
    if raw.get("outcome_uncertain"):
        return "unconfirmed"
    if raw.get("outcome") == "published" and job.platform_url:
        return "public"
    if (
        raw.get("publish_errcode") or raw.get("stage") == "rejected"
        or (raw.get("stage") in {"create_video", "create_image_text"} and raw.get("outcome") == "rejected")
    ):
        return "rejected"
    if raw.get("stage") in {"draft_only", "draft_readback_failed"}:
        return "draft"
    if raw.get("stage") in {"in_review", "pending_review"}:
        return "in_review"
    if job.platform_post_id and job.status == "success":
        return "submitted"
    return "unconfirmed"


def _to_article_out(a: Article) -> ArticleOut:
    links = []
    states = []
    for job in a.jobs:
        visibility = receipt_visibility(job)
        raw = job.raw_response or {}
        if (not job.superseded_by_job_id and (job.observations or raw.get("outcome_uncertain") or
                job.platform == "wechat_mp" and (raw.get("outcome") or raw.get("stage") == "draft_readback_failed") or
                job.platform in {"zhihu", "toutiao"} and job.status == "success") and visibility not in states):
            states.append(visibility)
        url = job.platform_url
        if job.observations:
            if visibility != "public":
                continue
            url = job.observations[0].url or url
        elif job.status != "success" or raw.get("stage") in {"draft_only", "submitted", "in_review", "pending_review"}:
            continue
        if not url:
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme == "https" and parsed.hostname and parsed.path.strip("/") and not parsed.username:
            link = {"platform": job.platform, "url": url}
            if link not in links:
                links.append(link)
    return ArticleOut(
        id=a.id,
        topic_id=a.topic_id,
        title=a.title,
        body=a.body,
        content_type=a.content_type,
        status=a.status,
        target_platforms=a.target_platforms,
        target_account_ids=a.target_account_ids,
        scheduled_at=a.scheduled_at,
        extra=a.extra,
        created_at=a.created_at,
        updated_at=a.updated_at,
        publication_links=links,
        publication_states=states,
        assets=[
            AssetRef(id=x.id, asset_type=x.asset_type, local_path=x.local_path, meta=x.meta)
            for x in a.assets
        ],
    )
