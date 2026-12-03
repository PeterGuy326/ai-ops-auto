"""Exact, single-account WeChat delivery delegated by a project owner."""

from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

from sqlalchemy import select, update

from ..accounts.manager import get_credential
from ..config import settings
from ..content.manager import receipt_visibility
from ..content.media_render import title_card
from ..content.workbench_media import vaulted_media
from ..core.enums import AccountHealth, ArticleStatus, JobStatus, Platform, PublisherKind
from ..core.models import Account, Article, CreatorConnection, PublicationPlan, PublishJob
from ..news.media import CJKFontUnavailable
from ..publishers.wechat_mp_api import WechatMpApiPublisher
from .assets import AssetVaultError
from .bindings import account_binding_digest
from .creation_schemas import PublicationLookup, WechatAccount, WechatAccounts, WechatPublication
from .digest import plan_digest
from .schemas import PublicationTarget, RendererBinding, RendererContract
from .service import AgentContractError
from .snapshot import publish_content_from_snapshot, stored_content_digest


DIRECT_AUTHORITY = "creator_wechat_direct"


def account_issue(db, account):
    if not settings.wechat_mp_api_publisher_enabled:
        return "工作台尚未启用公众号官方发表接口（WECHAT_MP_API_PUBLISHER_ENABLED）"
    if account.health not in {AccountHealth.HEALTHY, AccountHealth.UNKNOWN}:
        return "请先检查公众号账号状态"
    try:
        credential = get_credential(db, account.id)
    except ValueError:
        credential = {}
    except RuntimeError:
        return "工作台无法读取账号的加密凭据，请在账号管理中检查密钥"
    if not credential.get("appid") or not credential.get("secret"):
        return "此账号需要公众号 AppID 和 AppSecret，扫码会话仅支持草稿箱"
    return None


def list_accounts(db, topic_id):
    accounts = []
    for account in db.scalars(select(Account).where(
        Account.topic_id == topic_id, Account.platform == Platform.WECHAT_MP,
    ).order_by(Account.id)):
        issue = account_issue(db, account)
        accounts.append(WechatAccount(account_id=account.id, name=account.nickname,
                                      available=issue is None, detail=issue or "公开发表，不群发"))
    return WechatAccounts(accounts=accounts)


def schedule_publication(plane, db, principal, request):
    article = db.get(Article, request.article_id)
    if article is None or article.topic_id != request.topic_id:
        raise AgentContractError("draft_not_found", "本项目没有这篇稿件", status_code=404)
    if article.status != ArticleStatus.DRAFT:
        raise AgentContractError("draft_not_publishable", "稿件已进入发布流程，请查看原发布记录", status_code=409)
    from ..content.distributor import require_editorial_review

    try:
        require_editorial_review(db, article)
    except ValueError as exc:
        raise AgentContractError("editorial_review_required", str(exc), status_code=409) from exc
    account = db.get(Account, request.account_id)
    if not account or account.topic_id != request.topic_id or account.platform != Platform.WECHAT_MP:
        raise AgentContractError("target_unavailable", "请选择本项目内的公众号", status_code=404)
    issue = account_issue(db, account)
    if issue:
        raise AgentContractError("wechat_unavailable", issue, status_code=409)
    snapshot = plane._article_snapshot(article)
    if stored_content_digest(snapshot) != request.expected_content_digest:
        raise AgentContractError("revision_conflict", "稿件或配图已经变化，请核对最新版本", status_code=409)
    if len(article.title.strip()) > 64:
        raise AgentContractError("title_too_long", "公众号标题上限为 64 字", status_code=422)
    publisher = WechatMpApiPublisher()
    image_issue = publisher.inline_image_issue(publish_content_from_snapshot(snapshot))
    if image_issue:
        raise AgentContractError("local_image_reference", image_issue, status_code=422)
    now = datetime.now(UTC).replace(tzinfo=None)
    claimed = db.execute(update(Article).where(
        Article.id == article.id, Article.topic_id == request.topic_id,
        Article.status == ArticleStatus.DRAFT, Article.updated_at == article.updated_at,
    ).values(status=ArticleStatus.SCHEDULED, scheduled_at=now))
    if claimed.rowcount != 1:
        raise AgentContractError("revision_conflict", "稿件已变化，请查看内容库或原发布记录", status_code=409)
    if not snapshot.assets:
        cover = BytesIO()
        try:
            title_card(cover, article.title, image_format="JPEG")
            cover.seek(0)
            vaulted_media(db, article.id, cover, ".jpg", kind="image", source="external_tool",
                         meta={"name": "标题封面.jpg"})
        except CJKFontUnavailable:
            raise AgentContractError("cover_unavailable", "请配置 TECH_NEWS_FONT 中文字体或添加 JPEG 封面", status_code=409) from None
        except (ValueError, OSError, AssetVaultError):
            raise AgentContractError("cover_unavailable", "无法生成标题封面，请在稿件中添加 JPEG 封面", status_code=409) from None
        db.expire(article, ["assets"])
        snapshot = plane._article_snapshot(article)
    if any(asset.asset_type != "image" or Path(asset.storage_path).suffix.lower()
           not in {".jpg", ".jpeg", ".png"} for asset in snapshot.assets):
        raise AgentContractError("cover_invalid", "公众号封面和正文配图支持 JPEG、PNG 图片", status_code=422)
    content = publish_content_from_snapshot(snapshot)
    content.approved_publisher_kind = PublisherKind.WECHAT_MP_API.value
    material = publisher.agent_contract_digest_material(content)
    binding = RendererBinding.from_projection(renderer=RendererContract.model_validate(material["renderer"]),
                                              payload=material["payload"])
    content.approved_renderer_payload_digest = binding.payload_digest
    error = publisher._validate_content(content)
    if error:
        raise AgentContractError("unsupported_manuscript", error, status_code=422)
    target = PublicationTarget(account_id=account.id, platform=Platform.WECHAT_MP,
                               account_binding_digest=account_binding_digest(account), execution=binding)
    digest = stored_content_digest(snapshot)
    plan = PublicationPlan(
        article_id=article.id, state="scheduled", created_by=principal.principal_id,
        created_by_type=DIRECT_AUTHORITY, content_digest=digest, planned_for=now,
        plan_digest=plan_digest(content_digest=digest, targets=[target], planned_for=now),
        content_snapshot=snapshot.model_dump(mode="json"), targets=[target.model_dump(mode="json")],
    )
    db.add(plan)
    db.flush()
    job = PublishJob(article_id=article.id, plan_id=plan.id, account_id=account.id, platform=target.platform,
                     publisher_kind=PublisherKind.WECHAT_MP_API.value, approved_planned_for=now,
                     scheduled_at=now, status=JobStatus.PENDING, max_attempts=1)
    db.add(job)
    db.flush()
    return PublicationLookup(topic_id=article.topic_id, job_id=job.id)


def verify_delegation(db, plan, target, account):
    """A grant authorizes one public delivery for its own project, until revoked."""
    grant_id = plan.created_by.removeprefix("creator/")
    grant = db.get(CreatorConnection, int(grant_id)) if grant_id.isdecimal() else None
    if (not grant or plan.created_by != f"creator/{grant.id}" or grant.revoked_at is not None
            or "publish_wechat" not in grant.permissions or grant.topic_id != account.topic_id
            or grant.topic_id != plan.article.topic_id or len(plan.targets) != 1
            or target.platform != Platform.WECHAT_MP
            or target.execution.renderer.publisher_kind != PublisherKind.WECHAT_MP_API.value
            or target.execution.renderer.renderer_id != WechatMpApiPublisher.public_renderer.renderer_id
            or not settings.wechat_mp_api_publisher_enabled):
        raise ValueError("direct publication grant or account is no longer valid")


def publication_job(db, lookup):
    job = db.get(PublishJob, lookup.job_id)
    if (not job or not job.plan or job.plan.created_by_type != DIRECT_AUTHORITY
            or job.article.topic_id != lookup.topic_id
            or db.scalar(select(Account.topic_id).where(Account.id == job.account_id)) != lookup.topic_id):
        raise AgentContractError("publication_not_found", "本项目没有这条直接发表记录", status_code=404)
    return job


def publication_view(job):
    visibility = receipt_visibility(job)
    return WechatPublication(
        article_id=job.article_id, account_id=job.account_id, job_id=job.id, status=job.status,
        visibility=visibility, public_url=job.platform_url if visibility == "public" else None,
        detail=job.error if job.status in {"dead", "failed"} else None,
    )


async def refresh_status(plane, principal, lookup):
    with plane._session() as db:
        job = publication_job(db, lookup)
        raw = job.raw_response or {}
        if raw.get("outcome") != "publish_pending" or not raw.get("publish_id"):
            return publication_view(job)
        account = db.get(Account, job.account_id)
        if (account_issue(db, account) or account_binding_digest(account) != job.plan.targets[0]["account_binding_digest"]):
            return publication_view(job)
        credential = get_credential(db, account.id)
        publish_id = raw["publish_id"]
    publisher = WechatMpApiPublisher()
    receipt = await publisher.get_publish_status(credential, publish_id)
    with plane._session() as db:
        from .creation import _connected_grant
        from ..scheduler.worker import _sync_article_status
        _connected_grant(db, principal, lock=True)
        job = publication_job(db, lookup)
        raw = job.raw_response or {}
        if receipt and raw.get("outcome") == "publish_pending" and raw.get("publish_id") == publish_id:
            article_id, url = publisher.public_article(receipt)
            if url:
                job.platform_url = url
                job.platform_post_id = article_id or publish_id
                job.raw_response = {**raw, "outcome": "published", "article_id": article_id}
            elif publisher.rejected(receipt):
                job.status = JobStatus.FAILED
                job.error = "微信审核未通过，请查看公众号发表记录"
                job.raw_response = {**raw, "stage": "rejected", "outcome": "rejected",
                                    "publish_status": receipt["publish_status"]}
            if url or publisher.rejected(receipt):
                _sync_article_status(db, job.article_id)
        return publication_view(job)
