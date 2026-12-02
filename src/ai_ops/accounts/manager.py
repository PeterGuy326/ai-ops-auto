"""多账号管理 + 养号期 + 限流校验。"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..core.enums import AccountHealth, JobStatus, Platform
from ..core.external_identity import normalize_zhihu_external_account_id
from ..core.models import Account, PublishJob, Topic
from ..core.schemas import AccountIn, AccountOut
from .store import get_store


# 反风控固定指纹候选（少量真实组合，避免极端冷门）
_OS_POOL = ["windows", "macos"]
_SCREEN_POOL = [
    {"width": 1920, "height": 1080},
    {"width": 1536, "height": 864},
    {"width": 1440, "height": 900},
    {"width": 2560, "height": 1440},
]


@dataclass(slots=True)
class RateCheckResult:
    allowed: bool
    reason: str = ""
    retry_at: datetime | None = None

    def __bool__(self) -> bool:
        return self.allowed


def create_account(session: Session, data: AccountIn) -> AccountOut:
    blob = get_store().encrypt(data.credential_plain) if data.credential_plain else b""
    # tags/group/weight 合并进 profile（避免动 ORM schema）
    profile = dict(data.profile)
    # `proxy` is a reserved top-level input with URL validation. Do not allow
    # arbitrary profile JSON to bypass that validation.
    profile.pop("proxy", None)
    if data.tags:
        profile["tags"] = data.tags
    if data.group:
        profile["group"] = data.group
    if data.weight != 1:
        profile["weight"] = data.weight
    if data.proxy:
        profile["proxy"] = data.proxy

    # 校验 topic_id 存在性（避免悬空外键）
    if data.topic_id is not None:
        if session.get(Topic, data.topic_id) is None:
            raise ValueError(f"topic {data.topic_id} 不存在")

    a = Account(
        platform=data.platform,
        platform_identifier=(data.platform_identifier or "").strip() or None,
        nickname=data.nickname,
        profile=profile,
        topic_id=data.topic_id,
        encrypted_credential=blob,
        daily_quota=data.daily_quota,
        health=AccountHealth.UNKNOWN,
    )
    session.add(a)
    session.flush()
    return _to_out(a)


def assign_project(session: Session, account_id: int, topic_id: int | None, *, unassigned_only=False) -> Account:
    account = session.get(Account, account_id, with_for_update=True, populate_existing=True)
    if account is None or (unassigned_only and account.topic_id is not None):
        raise ValueError("账号已归属或不存在")
    if account.topic_id == topic_id:
        return account
    if topic_id is not None and session.get(Topic, topic_id) is None:
        raise ValueError(f"topic {topic_id} 不存在")
    running = select(PublishJob.id).where(
        PublishJob.account_id == account_id, PublishJob.status == JobStatus.RUNNING,
    ).exists()
    changed = session.execute(update(Account).where(
        Account.id == account_id, Account.topic_id == account.topic_id, ~running,
    ).values(topic_id=topic_id).execution_options(synchronize_session="fetch"))
    if changed.rowcount != 1:
        raise ValueError("账号归属已变化或有正在执行的发布任务，请稍后重试")
    return account


def update_account(session: Session, account_id: int, data) -> AccountOut:
    """PATCH /accounts/{id}：部分更新（含覆盖加密凭证）。"""
    # -1 clears the binding; omitted topic_id leaves it alone.
    a = (assign_project(session, account_id, None if data.topic_id == -1 else data.topic_id)
         if data.topic_id is not None else session.get(Account, account_id))
    if a is None:
        raise ValueError(f"account {account_id} not found")

    if data.nickname is not None:
        a.nickname = data.nickname
    if data.daily_quota is not None:
        a.daily_quota = data.daily_quota
    if data.credential_plain is not None:
        a.encrypted_credential = get_store().encrypt(data.credential_plain)

    profile = dict(a.profile or {})
    if data.tags is not None:
        profile["tags"] = data.tags
    if data.group is not None:
        profile["group"] = data.group
    if data.weight is not None:
        profile["weight"] = data.weight
    if data.proxy is not None:
        # 空串 = 显式清空；非 None 才覆盖
        if data.proxy == "":
            profile.pop("proxy", None)
        else:
            profile["proxy"] = data.proxy
    if data.external_account_id is not None:
        if data.external_account_id == "":
            profile.pop("external_account_id", None)
        elif Platform(a.platform) == Platform.ZHIHU:
            try:
                profile["external_account_id"] = normalize_zhihu_external_account_id(
                    data.external_account_id
                )
            except ValueError:
                raise ValueError(
                    "知乎 external_account_id 必须使用 zhihu:id:<whoami.id>"
                ) from None
        else:
            raise ValueError("当前平台尚未定义 external_account_id 更新契约")
    a.profile = profile

    session.flush()
    return _to_out(a)


def delete_account(session: Session, account_id: int) -> bool:
    # Execute here so that foreign key conflicts reach the caller before it
    # reports success. This covers concurrent jobs, exports and inbox transfers.
    try:
        result = session.execute(delete(Account).where(Account.id == account_id))
    except IntegrityError as exc:
        raise ValueError("账号已有发布记录（含待执行的排期）、导出记录或素材交付记录，需保留此账号以便查阅。") from exc
    return result.rowcount == 1


def list_accounts(session: Session, platform=None, by_topic: int | None = None) -> list[AccountOut]:
    q = session.query(Account)
    if platform is not None:
        q = q.filter(Account.platform == platform)
    if by_topic is not None:
        q = q.filter(Account.topic_id == by_topic)
    return [_to_out(a) for a in q.all()]


def get_credential(session: Session, account_id: int) -> dict:
    a = session.get(Account, account_id)
    if a is None or not a.encrypted_credential:
        raise ValueError(f"account {account_id} 没有凭证")
    return get_store().decrypt(a.encrypted_credential)


def update_health(session: Session, account_id: int, health: AccountHealth) -> None:
    a = session.get(Account, account_id)
    if a is None:
        return
    a.health = health
    a.last_health_check_at = datetime.utcnow()


def mark_published(session: Session, account_id: int) -> None:
    a = session.get(Account, account_id)
    if a is None:
        return
    a.last_publish_at = datetime.utcnow()


def is_in_nurture_period(account: Account, days: int | None = None) -> bool:
    """新账号 nurture_days 天内禁止发布（养号期）。"""
    threshold = days if days is not None else settings.nurture_days
    if threshold <= 0:
        return False
    return account.created_at + timedelta(days=threshold) > datetime.utcnow()


def check_rate_limit(
    session: Session,
    account_id: int,
    *,
    exclude_job_id: int | None = None,
) -> RateCheckResult:
    """发布前限流校验：养号期 + 最小间隔 + 单日上限。

    返回 RateCheckResult，allowed=False 时附带 reason 写入 job.error。
    """
    account = session.get(Account, account_id)
    if account is None:
        return RateCheckResult(False, f"account {account_id} 不存在")

    now = datetime.utcnow()

    # 1. 养号期
    if is_in_nurture_period(account):
        eligible_at = account.created_at + timedelta(days=settings.nurture_days)
        days_left = (
            eligible_at - now
        ).days + 1
        return RateCheckResult(
            False,
            f"养号期未结束（剩余 ~{days_left} 天，配置 nurture_days={settings.nurture_days}）",
            retry_at=eligible_at,
        )

    # 2. 最小间隔
    if account.last_publish_at:
        elapsed = (now - account.last_publish_at).total_seconds()
        if elapsed < settings.publish_min_interval_seconds:
            wait = settings.publish_min_interval_seconds - int(elapsed)
            return RateCheckResult(
                False,
                f"距上次发布仅 {int(elapsed)}s，最小间隔 {settings.publish_min_interval_seconds}s（还需等 {wait}s）",
                retry_at=account.last_publish_at
                + timedelta(seconds=settings.publish_min_interval_seconds),
            )

    # 3. 单日上限（按当天成功 + 正在外呼的 job 计数）。RETRYING 代表上次外呼
    # 已明确失败，不应继续占额度；否则同账号多个 retry job 会互相占坑到次日。
    today_start = datetime(now.year, now.month, now.day)
    cap = min(account.daily_quota or settings.publish_max_per_day, settings.publish_max_per_day)
    count_query = session.query(func.count(PublishJob.id)).filter(
        PublishJob.account_id == account_id,
        PublishJob.started_at >= today_start,
        PublishJob.status.in_([JobStatus.SUCCESS, JobStatus.RUNNING]),
    )
    # execute_job 先 CAS 成 RUNNING 再做门禁；当前 job 不能把自己占用的
    # 名额重复计入，否则 cap=1 时第一条永远被拒绝。
    if exclude_job_id is not None:
        count_query = count_query.filter(PublishJob.id != exclude_job_id)
    today_count = count_query.scalar() or 0
    if today_count >= cap:
        return RateCheckResult(
            False,
            f"今日发布数 {today_count} 已达上限 {cap}（min(daily_quota, publish_max_per_day)）",
            retry_at=today_start + timedelta(days=1),
        )

    return RateCheckResult(True, "ok")


def get_account_proxy(account: Account) -> str:
    """优先 account.profile.proxy，回退到 settings.browser_proxy（共享代理仅作兜底）。

    一机一号一 IP 是反风控核心，强烈建议每个账号配独立代理。
    """
    if account is None:
        return settings.browser_proxy or ""
    return (account.profile or {}).get("proxy") or settings.browser_proxy or ""


def get_account_fingerprint(account: Account) -> dict:
    """按 account.id 派生稳定指纹（OS + 屏幕分辨率），保证同账号每次 launch 指纹一致。

    返回字段对齐 camoufox.AsyncCamoufox 的 launch 参数：
      - os: list[str]，单元素
      - screen: dict{width,height}
      - locale: str
    """
    if account is None or account.id is None:
        h = b"\x00" * 32
    else:
        h = hashlib.sha256(f"xhs:fp:{account.id}".encode()).digest()
    os_choice = _OS_POOL[h[0] % len(_OS_POOL)]
    screen = _SCREEN_POOL[h[1] % len(_SCREEN_POOL)]
    return {
        "os": [os_choice],
        "screen": screen,
        "locale": "zh-CN",
    }


def _to_out(a: Account) -> AccountOut:
    from .health_monitor import get_ban_probe_at

    profile = dict(a.profile or {})
    if a.platform_identifier:
        profile["platform_identifier"] = a.platform_identifier
    # Legacy databases may contain secrets in profile. Keep runtime compatibility
    # internally, but never project common credential fields back through the API.
    sensitive_fragments = ("password", "passwd", "secret", "token", "cookie", "credential", "api_key")
    profile = {
        key: value
        for key, value in profile.items()
        if not any(fragment in key.lower() for fragment in sensitive_fragments)
    }
    return AccountOut(
        id=a.id,
        platform=a.platform,
        nickname=a.nickname,
        profile=profile,
        topic_id=a.topic_id,
        health=a.health,
        risk_level=a.risk_level,
        daily_quota=a.daily_quota,
        last_publish_at=a.last_publish_at,
        last_health_check_at=a.last_health_check_at,
        health_recheck_at=get_ban_probe_at(a),
        created_at=a.created_at,
    )
