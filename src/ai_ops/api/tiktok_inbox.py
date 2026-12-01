"""Operator-approved handoff of a verified local video to a single TikTok creator."""

from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..accounts.manager import get_credential
from ..agent_contract.assets import AssetVaultError, VaultedAsset, open_verified_vaulted_asset
from ..config import settings
from ..core.models import Account, Article, ArticleEditorial, Asset, TikTokInboxTransfer
from ..publishers.tiktok_inbox import InboxRejected, InboxUnavailable, TikTokInbox
from .auth import require_api_key
from .dependencies import get_session

router = APIRouter(
    prefix="/topics/{topic_id}/articles/{article_id}/tiktok-inbox",
    dependencies=[Depends(require_api_key)],
)
DB = Annotated[Session, Depends(get_session)]
adapter = TikTokInbox()


class Delivery(BaseModel):
    account_id: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    approve_upload: Literal[True]


def video_asset(db, topic_id, article_id):
    art = db.get(Article, article_id)
    editorial = db.get(ArticleEditorial, article_id)
    state = editorial.record if editorial else {}
    if (
        not art
        or art.topic_id != topic_id
        or state.get("media_kind") != "video"
        or not state.get("rendered_from")
    ):
        raise HTTPException(404, "本项目没有这份视频成品")
    render = next((a for a in state.get("media_assets", []) if a.get("role") == "render"), {})
    asset = db.get(Asset, render["edition_asset_id"]) if render.get("edition_asset_id") else None
    if (
        not asset
        or asset.article_id != article_id
        or asset.asset_type != "video"
        or asset.storage_kind != "agent_vault_v1"
        or asset.content_sha256 != render.get("sha256")
        or not asset.size_bytes
        or not asset.content_sha256
        or Path(asset.local_path).suffix.lower() != ".mp4"
    ):
        raise HTTPException(409, "成品缺少已核对的 MP4 文件")
    return asset


def receipt(row):
    return {
        "id": row.id,
        "state": row.state,
        "account_id": row.account_id,
        "transfer_id": row.transfer_id,
    }


@router.get("")
def describe(topic_id: int, article_id: int, db: DB):
    asset = video_asset(db, topic_id, article_id)
    accounts = db.scalars(
        select(Account).where(Account.topic_id == topic_id, Account.platform == "tiktok")
    )
    transfers = db.scalars(
        select(TikTokInboxTransfer).where(TikTokInboxTransfer.article_id == article_id)
    )
    return {
        "enabled": settings.tiktok_inbox_upload_enabled,
        "sha256": asset.content_sha256,
        "accounts": [{"id": a.id, "name": a.nickname} for a in accounts],
        "transfers": [receipt(t) for t in transfers],
    }


async def verified_credential(db, topic_id, account_id):
    if not settings.tiktok_inbox_upload_enabled:
        raise HTTPException(409, "尚未启用 TikTok 收件箱交付")
    account = db.get(Account, account_id)
    if not account or account.platform != "tiktok" or account.topic_id != topic_id:
        raise HTTPException(404, "所选账号不属于当前项目的 TikTok 渠道")
    try:
        auth = get_credential(db, account_id)
        await adapter.verify_account(auth)
    except (ValueError, TypeError):
        raise HTTPException(
            422, "无法核对 TikTok 授权身份，请检查本账号的用户令牌、open_id 和授权范围"
        ) from None
    return auth


@router.post("")
async def deliver(topic_id: int, article_id: int, data: Delivery, db: DB):
    asset = video_asset(db, topic_id, article_id)
    if asset.content_sha256 != data.sha256:
        raise HTTPException(409, "成品内容已变化，请重新预览后确认")
    auth = await verified_credential(db, topic_id, data.account_id)
    query = select(TikTokInboxTransfer).where(
        TikTokInboxTransfer.article_id == article_id,
        TikTokInboxTransfer.account_id == data.account_id,
        TikTokInboxTransfer.sha256 == data.sha256,
    )
    row = db.scalar(query)
    if row and row.state not in {"rejected", "failed"}:
        return receipt(row)
    try:
        opened = open_verified_vaulted_asset(
            VaultedAsset(asset.content_sha256, asset.size_bytes, Path(asset.local_path)),
            vault_root=settings.agent_asset_vault_root,
            max_bytes=settings.agent_asset_max_bytes,
        )
    except (OSError, AssetVaultError):
        raise HTTPException(409, "成片完整性校验失败，请重新制作或导入") from None
    with closing(opened.handle) as stream:
        if row:
            result = db.execute(
                update(TikTokInboxTransfer)
                .where(
                    TikTokInboxTransfer.id == row.id,
                    TikTokInboxTransfer.state.in_(("failed", "rejected")),
                )
                .values(state="starting", transfer_id=None)
            )
            if not result.rowcount:
                db.refresh(row)
                return receipt(row)
        else:
            row = TikTokInboxTransfer(
                article_id=article_id,
                account_id=data.account_id,
                sha256=data.sha256,
                state="starting",
            )
            try:
                with db.begin_nested():
                    db.add(row)
                    db.flush()
            except IntegrityError:
                existing = db.scalar(query)
                if existing is None:
                    raise
                return receipt(existing)
        db.commit()  # Record the unique intent before TikTok can receive an upload.
        try:
            row.transfer_id, upload_url = await adapter.initialize(auth, opened.size_bytes)
            row.state = "uploading"
            db.commit()
        except InboxRejected:
            row.state = "rejected"
            return receipt(row)
        except InboxUnavailable:
            row.state = "unknown"
            return receipt(row)
        transfer_id = row.transfer_id
        try:
            await adapter.upload(stream, opened.size_bytes, upload_url)
            state = "processing"
        except (InboxUnavailable, OSError):
            state = "unknown"
        db.execute(
            update(TikTokInboxTransfer)
            .where(
                TikTokInboxTransfer.id == row.id,
                TikTokInboxTransfer.transfer_id == transfer_id,
                TikTokInboxTransfer.state == "uploading",
            )
            .values(state=state)
        )
        db.refresh(row)
        return receipt(row)


@router.post("/{transfer}/check")
async def check(topic_id: int, article_id: int, transfer: int, db: DB):
    video_asset(db, topic_id, article_id)
    row = db.get(TikTokInboxTransfer, transfer)
    if not row or row.article_id != article_id:
        raise HTTPException(404, "本稿没有该传输记录")
    if not row.transfer_id or row.state in {"creator_finished", "rejected", "failed"}:
        return receipt(row)
    auth = await verified_credential(db, topic_id, row.account_id)
    previous, transfer_id = row.state, row.transfer_id
    try:
        state = await adapter.status(auth, transfer_id)
    except (InboxRejected, InboxUnavailable):
        raise HTTPException(502, "尚未读到 TikTok 状态，可稍后重新查询") from None
    if state in {"failed", "creator_finished", "inbox"} or (
        state == "processing" and previous not in {"inbox", "uploading"}
    ):
        db.execute(
            update(TikTokInboxTransfer)
            .where(
                TikTokInboxTransfer.id == transfer,
                TikTokInboxTransfer.transfer_id == transfer_id,
                TikTokInboxTransfer.state == previous,
            )
            .values(state=state)
        )
    db.refresh(row)
    return receipt(row)
