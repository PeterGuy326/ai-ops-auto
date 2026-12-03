"""素材分发中台 —— 「入库待审 → 人工审核 → 按账号扇出分发 → 留痕」。

底层逻辑（对齐 Article 状态机，刻意为之）：
  DRAFT(待审) → READY(审过) → SCHEDULED(已分发) → PUBLISHING → PUBLISHED

  - **不直发**：所有生成产物（文章/视频/博客/播客）先 `stage_to_library` 落成
    Article(status=DRAFT)，进素材库等人工审核（转 READY）。
  - **审后分发**：`distribute` 只接受 READY 的素材，按目标账号扇出成 N 条
    PublishJob（每条 = 一个账号在一个平台的分发记录），随后素材转 SCHEDULED。
  - **按账号留痕**：PublishJob 挂 account_id + platform + status + platform_url，
    `list_account_jobs` 即可按个人账号查全部分发记录。真发布仍由 scheduler.worker
    消费 PublishJob（含 rate-limit / 风控间隔 / metrics 闭环），本模块不绕过。
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..core.enums import (
    AccountHealth,
    ArticleStatus,
    AssetSource,
    AssetType,
    ContentType,
    JobStatus,
    Platform,
)
from ..core.models import Account, Article, Asset, PublishJob
from ..core.time import as_utc_naive

# content_type → 该类素材的「主资产」类型（用于把文件挂成 Asset）
_VIDEO_TYPES = {ContentType.VIDEO}
_AUDIO_TYPES = {ContentType.AUDIO}


def stage_to_library(
    session: Session,
    *,
    topic_id: int,
    title: str,
    content_type: ContentType,
    body: str = "",
    video_paths: Sequence[str] = (),
    image_paths: Sequence[str] = (),
    audio_paths: Sequence[str] = (),
    target_platforms: Sequence[Platform] = (),
    source: AssetSource = AssetSource.AI_GENERATED,
    extra: Optional[dict] = None,
) -> Article:
    """把一份生成产物落进素材库，状态 = DRAFT(待审)。

    文章/视频/博客/播客通用：正文进 body，文件进 Asset。**不分发**——等审核。
    """
    art = Article(
        topic_id=topic_id,
        title=title,
        body=body,
        content_type=content_type,
        status=ArticleStatus.DRAFT,
        target_platforms=[p.value if isinstance(p, Platform) else p for p in target_platforms],
        extra=extra or {},
    )
    session.add(art)
    session.flush()

    for path in video_paths:
        session.add(
            Asset(
                article_id=art.id,
                asset_type=AssetType.VIDEO,
                source=source,
                local_path=path,
                meta={},
            )
        )
    for path in image_paths:
        session.add(
            Asset(
                article_id=art.id,
                asset_type=AssetType.IMAGE,
                source=source,
                local_path=path,
                meta={},
            )
        )
    for path in audio_paths:
        session.add(
            Asset(
                article_id=art.id,
                asset_type=AssetType.AUDIO,
                source=source,
                local_path=path,
                meta={},
            )
        )
    session.flush()
    return art


def stage_clip_plan(
    session: Session,
    topic_id: int,
    plan,
    *,
    title: str,
    tags: Sequence[str] = (),
) -> list[Article]:
    """ScriptToDramaPipeline/ClipToPublishPipeline 的 ClipPublishPlan → 素材库(DRAFT)。

    一条切片(视频) = 一份素材，target_platforms = 该切片在计划里覆盖的所有平台。
    生成即入库待审，不直发。
    """
    # 按 source_clip_path 归并：同一切片多平台 → 一份素材，多目标平台
    by_clip: dict[str, dict] = {}
    for item in plan.items:
        clip = item.source_clip_path
        slot = by_clip.setdefault(clip, {"platforms": [], "content": item.content})
        if item.platform not in slot["platforms"]:
            slot["platforms"].append(item.platform)

    arts: list[Article] = []
    for clip, slot in by_clip.items():
        content = slot["content"]
        arts.append(
            stage_to_library(
                session,
                topic_id=topic_id,
                title=title,
                content_type=ContentType.VIDEO,
                body=content.body,
                video_paths=[clip],
                target_platforms=slot["platforms"],
                extra={**(content.extra or {}), "tags": list(tags) or list(content.tags)},
            )
        )
    return arts


def stage_podcast_result(
    session: Session, topic_id: int, result, *, target_platforms: Sequence[Platform] = ()
) -> Article:
    """TopicToPodcastPipeline 的 PodcastResult → 素材库(DRAFT，AUDIO)。"""
    art = result.artifact
    audio = art.audio_path or art.audio_url
    pc = result.publish_content
    return stage_to_library(
        session,
        topic_id=topic_id,
        title=(pc.title if pc else art.title) or "AI 播客",
        content_type=ContentType.AUDIO,
        body=(pc.body if pc else ""),
        audio_paths=[audio] if audio else (),
        target_platforms=target_platforms,
        extra={"episode_id": art.episode_id, "audio_url": art.audio_url, "credits": art.credits},
    )


def stage_blog_content(
    session: Session,
    topic_id: int,
    *,
    title: str,
    body: str,
    target_platforms: Sequence[Platform] = (),
    image_paths: Sequence[str] = (),
    extra: Optional[dict] = None,
) -> Article:
    """博客/长文正文 → 素材库(DRAFT，LONG_ARTICLE)。"""
    return stage_to_library(
        session,
        topic_id=topic_id,
        title=title,
        content_type=ContentType.LONG_ARTICLE,
        body=body,
        image_paths=image_paths,
        target_platforms=target_platforms,
        extra=extra or {},
    )


_BACKFILL_TOPIC_NAME = "历史导入"


def _get_or_create_backfill_topic(session: Session) -> int:
    from ..core.models import Topic

    t = session.execute(
        select(Topic).where(Topic.name == _BACKFILL_TOPIC_NAME)
    ).scalar_one_or_none()
    if t is None:
        t = Topic(name=_BACKFILL_TOPIC_NAME, category="backfill", notes="历史/手动已发内容回填")
        session.add(t)
        session.flush()
    return t.id


def import_published_post(
    session: Session,
    account_id: int,
    *,
    title: str,
    content_type: ContentType = ContentType.IMAGE_TEXT,
    body: str = "",
    platform_url: Optional[str] = None,
    platform_post_id: Optional[str] = None,
    published_at: Optional[datetime] = None,
    topic_id: Optional[int] = None,
    extra: Optional[dict] = None,
) -> PublishJob:
    """回填一条「历史/手动已发」内容，纳入按账号管理 + 喂查重。

    底层逻辑：历史内容没走过本系统，但要让「按账号留痕 / dedup 查重 / 数据统计」
    看到它。因此造一份 Article(status=PUBLISHED) + 一条 PublishJob(status=SUCCESS,
    挂 account_id + platform_url)。平台取自账号；published_at 记到 finished_at。

    幂等：同账号 + 同 platform_post_id（或 platform_url）已存在则不重复导入。
    """
    acc = session.get(Account, account_id)
    if acc is None:
        raise ValueError(f"账号 {account_id} 不存在")

    if topic_id is not None and acc.topic_id is not None and topic_id != acc.topic_id:
        raise ValueError("回填项目与账号归属不同")
    if acc.platform == Platform.DOUYIN and not (
        (platform_post_id or "").strip() or (platform_url or "").strip()
    ):
        raise ValueError("请先在抖音创作者中心确认作品已公开，再填写作品 ID 或公开链接")

    wechat = acc.platform == Platform.WECHAT_MP
    if wechat:
        from ..publishers.wechat_evidence import public_article_url, receipt_id, redact_credentials

        platform_url = public_article_url(platform_url)
        if not platform_url:
            raise ValueError("公众号已发表回填需要一条公开文章链接")
        if platform_post_id is not None and not receipt_id(platform_post_id):
            raise ValueError("公众号公开文章 ID 无效")
        platform_post_id = receipt_id(platform_post_id)
        title, body = redact_credentials(title), redact_credentials(body)
        extra = None
        # Use an account row write lock in both SQLite and PostgreSQL. Keep the
        # canonical lookup and insert in the request's enclosing transaction.
        session.execute(update(Account).where(Account.id == account_id).values(id=Account.id))
        from .manager import receipt_visibility

        rows = session.scalars(select(PublishJob).where(
            PublishJob.account_id == account_id, PublishJob.status == JobStatus.SUCCESS,
            PublishJob.platform_url.is_not(None),
        ).order_by(PublishJob.id)).all()
        for existing in rows:
            existing_url = public_article_url(existing.platform_url)
            if not existing_url or receipt_visibility(existing) not in {"public", "submitted"}:
                continue
            if existing_url == platform_url or (platform_post_id and existing.platform_post_id == platform_post_id):
                if existing.platform_url != existing_url:
                    existing.platform_url = existing_url
                if not existing.platform_post_id and platform_post_id:
                    existing.platform_post_id = platform_post_id
                if not existing.finished_at and published_at:
                    existing.finished_at = published_at
                return existing

    # 幂等去重：按 (account_id, platform_post_id|platform_url)
    if not wechat and (platform_post_id or platform_url):
        existing = session.execute(
            select(PublishJob).where(
                PublishJob.account_id == account_id,
                (PublishJob.platform_post_id == platform_post_id)
                if platform_post_id
                else (PublishJob.platform_url == platform_url),
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

    art = Article(
        topic_id=topic_id or acc.topic_id or _get_or_create_backfill_topic(session),
        title=title,
        body=body,
        content_type=content_type,
        status=ArticleStatus.PUBLISHED,  # 历史已发 → 终态
        target_platforms=[
            acc.platform.value if isinstance(acc.platform, Platform) else acc.platform
        ],
        extra={**(extra or {}), "backfill": True},
    )
    session.add(art)
    session.flush()

    job = PublishJob(
        article_id=art.id,
        account_id=account_id,
        platform=acc.platform,
        status=JobStatus.SUCCESS,  # 历史已成功发布
        platform_url=platform_url,
        platform_post_id=platform_post_id,
        finished_at=published_at,
        raw_response={"backfill": True, **({"stage": "published_history"} if wechat else {})},
    )
    session.add(job)
    session.flush()
    return job


def import_published_bulk(
    session: Session, account_id: int, posts: Sequence[dict]
) -> list[PublishJob]:
    """批量回填历史发布。posts 每项是 import_published_post 的 kwargs（不含 account_id）。"""
    out: list[PublishJob] = []
    for p in posts:
        out.append(import_published_post(session, account_id, **p))
    return out


def require_editorial_review(session: Session, art: Article) -> None:
    from .project_writing import require_news_review

    require_news_review(session, art)
    if isinstance((art.extra or {}).get("_tech_news"), dict):
        from ..core.models import ArticleEditorial, ProjectWritingProfile
        from ..news.editorial_line import current
        from .project_writing import has_review_rules, review_version, writing_context

        rules = writing_context(session, art.topic_id)
        if session.get(ProjectWritingProfile, art.topic_id) is not None and has_review_rules(rules):
            history = session.get(ArticleEditorial, art.id)
            verdict = (history.record if history else {}).get("writing_review")
            if verdict and verdict.get("version") != review_version(art, rules):
                verdict = None
        else:
            verdict = current(art)
        if verdict is None:
            raise ValueError("这篇稿还没按内容路线审核，先在「内容路线」页点一次审查")
        if not verdict.get("conforms"):
            raise ValueError(
                "这篇稿不符合内容路线，不能发布。" + (verdict.get("reason") or "")[:120]
            )


def approve(session: Session, article_id: int) -> Article:
    """人工审核通过：DRAFT → READY。

    流水线做的稿（带 ``_tech_news``）还要过内容路线这一关：必须有一份针对当前路线、
    结论为「符合」的审核记录，否则不能进入可发布状态。主人手写的稿和归档作品不受影响。
    """
    art = session.get(Article, article_id)
    if art is None:
        raise ValueError(f"素材 {article_id} 不存在")
    from .manager import is_personal_edition
    if is_personal_edition(session, article_id):
        raise ValueError("平台稿需通过绑定账号和时间的发布计划审批")
    if art.status != ArticleStatus.DRAFT:
        raise ValueError(f"只有 DRAFT(待审) 可审核通过，当前 {art.status}")
    require_editorial_review(session, art)
    art.status = ArticleStatus.READY
    session.flush()
    return art


def distribute(
    session: Session,
    article_id: int,
    account_ids: Optional[Sequence[int]] = None,
    *,
    scheduled_at: Optional[datetime] = None,
    require_ready: bool = True,
) -> list[PublishJob]:
    """把审过的素材按账号扇出成分发记录（PublishJob）。

    - 审核闸：require_ready=True 时，仅 READY 素材可分发（DRAFT 直接拒，防止误直发）。
    - 目标账号：显式 account_ids 优先；否则按素材 target_platforms 取该平台所有账号。
    - 每个账号建一条 PublishJob（platform 取自账号），即「按个人账号留痕」。
    - 分发后素材转 SCHEDULED；真发布由 worker 消费（不在此直发，保留风控闭环）。
    """
    art = session.get(Article, article_id)
    from .manager import is_personal_edition
    if is_personal_edition(session, article_id):
        raise ValueError("平台稿需使用已批准的发布计划排程")
    if art is None:
        raise ValueError(f"素材 {article_id} 不存在")
    if require_ready and art.status != ArticleStatus.READY:
        raise ValueError(f"素材未审核通过（需 READY，当前 {art.status}），不能分发。请先 approve。")

    require_editorial_review(session, art)
    accounts = _resolve_accounts(session, art, account_ids)
    if not accounts:
        raise ValueError("没有可分发的目标账号（检查 target_platforms / account_ids）")

    # Unless the caller explicitly overrides it, a fan-out job inherits the
    # Article plan. Dropping this value turns a future Article into an immediate
    # due job as soon as AUTO_PUBLISH_ENABLED is enabled.
    effective_scheduled_at = as_utc_naive(
        scheduled_at if scheduled_at is not None else art.scheduled_at
    )

    # Claim the Article before creating any jobs.  Agent-contract scheduling
    # uses the same state transition, so this compare-and-swap closes the race
    # where legacy distribution and an exact approved plan both observe READY
    # and fan out competing jobs for the same content.
    allowed_states = {ArticleStatus.READY}
    if not require_ready:
        allowed_states.add(ArticleStatus.DRAFT)
    current_status = ArticleStatus(art.status)
    if current_status not in allowed_states:
        raise ValueError(f"素材状态不可分发（当前 {current_status.value}）；可能已被另一排期占用。")
    claimed = session.execute(
        update(Article)
        .where(
            Article.id == art.id,
            Article.topic_id == art.topic_id,
            Article.status == current_status,
        )
        .values(status=ArticleStatus.SCHEDULED, updated_at=datetime.utcnow())
        .execution_options(synchronize_session="fetch")
    )
    if claimed.rowcount != 1:
        raise ValueError("素材已被另一分发或排期并发占用，请刷新后重试。")

    jobs: list[PublishJob] = []
    for acc in accounts:
        job = PublishJob(
            article_id=art.id,
            account_id=acc.id,
            platform=acc.platform,
            status=JobStatus.PENDING,
            scheduled_at=effective_scheduled_at,
        )
        session.add(job)
        jobs.append(job)
    session.flush()
    return jobs


def list_account_jobs(session: Session, account_id: int, *, limit: int = 100) -> list[PublishJob]:
    """按个人账号查全部分发记录（最新优先）——留痕查询。"""
    q = (
        select(PublishJob)
        .where(PublishJob.account_id == account_id)
        .order_by(PublishJob.created_at.desc())
        .limit(limit)
    )
    return list(session.execute(q).scalars().all())


def _resolve_accounts(
    session: Session, art: Article, account_ids: Optional[Sequence[int]]
) -> list[Account]:
    runnable_health = {
        AccountHealth.HEALTHY,
        AccountHealth.UNKNOWN,
    }
    if account_ids:
        rows = (
            session.execute(select(Account).where(Account.id.in_(list(account_ids))).order_by(Account.id).with_for_update())
            .scalars()
            .all()
        )
        if set(account_ids) != {row.id for row in rows} or any(row.topic_id not in (None, art.topic_id) for row in rows):
            raise ValueError("目标账号不存在或属于其他项目")
        blocked = [row for row in rows if AccountHealth(row.health) not in runnable_health]
        if blocked:
            details = ", ".join(f"{row.id}:{AccountHealth(row.health).value}" for row in blocked)
            raise ValueError(f"目标账号健康状态不可分发: {details}")
        return list(rows)
    # 未指定账号：按素材 target_platforms 取这些平台下所有账号
    platforms = [
        Platform(p) if not isinstance(p, Platform) else p for p in (art.target_platforms or [])
    ]
    if not platforms:
        return []
    rows = (
        session.execute(
            select(Account)
            .where(Account.platform.in_([p.value for p in platforms]))
            .where((Account.topic_id == art.topic_id) | Account.topic_id.is_(None))
            .where(Account.health.in_([health.value for health in runnable_health]))
            .order_by(Account.id)
            .with_for_update()
        )
        .scalars()
        .all()
    )
    return list(rows)
