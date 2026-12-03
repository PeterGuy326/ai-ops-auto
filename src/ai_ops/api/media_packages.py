"""Build an editable, project-bound media edition without contacting external providers."""

from contextlib import closing
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agent_contract.assets import AssetVaultError, VaultedAsset, open_verified_vaulted_asset
from ..config import settings
from ..content.media_packages import BILIBILI_FILES, MEDIA_TYPES, SOURCE_ASSETS, bilibili_article_fields
from ..content.media_render import render
from ..content.workbench_media import vaulted_media
from ..core.models import Article, ArticleEditorial, Asset
from ..core.time import as_utc_naive
from ..agent_contract.digest import canonical_sha256
from .auth import require_api_key
from .dependencies import get_session
from .personal_editorial import copy_asset, record, save_record

router = APIRouter(dependencies=[Depends(require_api_key)])


class MediaSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    medium: Literal["video", "podcast", "blog"]
    revision: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


@router.post("/topics/{topic_id}/articles/{article_id}/media-editions")
def create_media_edition(
    topic_id: int, article_id: int, data: MediaSelection, db: Session = Depends(get_session)
):
    art = db.get(Article, article_id)
    if art is None or art.topic_id != topic_id:
        raise HTTPException(404, "本项目没有这篇稿件")
    state = record(db, art.id)
    editions = state.get("media_editions", {})
    existing = editions.get(data.revision, {}).get(data.medium)
    if existing:
        child = db.get(Article, existing)
        origin = record(db, existing).get("parent") or {}
        if (
            child is None
            or child.topic_id != topic_id
            or origin.get("id") != art.id
            or origin.get("revision") != data.revision
        ):
            raise HTTPException(409, "已生成素材包的项目或来源记录发生变化，请核对")
        return {"article_id": existing}
    saved = state.get("revisions", {}).get(data.revision)
    if (
        art.status != "draft"
        or state.get("parent")
        or state.get("proposal")
        or not saved
        or state.get("final") != data.revision
        or saved["body"] != art.body
        or saved["title"] != art.title
    ):
        raise HTTPException(409, "请先在本项目确认当前母稿的定稿版本")
    accepted = [a for a in art.assets if a.asset_type in SOURCE_ASSETS[data.medium]]
    platforms = ["github_pages"] if data.medium == "blog" else []
    if data.medium == "video" and any(a.asset_type == "video" for a in accepted):
        platforms = ["bilibili"]
    child = Article(
        topic_id=topic_id,
        content_type=MEDIA_TYPES[data.medium],
        title=saved["title"],
        body=saved["body"],
        target_platforms=platforms,
    )
    db.add(child)
    db.flush()
    sources = []
    for position, asset in enumerate(accepted, start=1):
        copied_id = copy_asset(db, child.id, asset)
        sources.append(
            {
                "source_asset_id": asset.id,
                "edition_asset_id": copied_id,
                "kind": asset.asset_type,
                "file": f"{position:02d}{Path(asset.local_path).suffix.lower()}",
            }
        )
    db.add(
        ArticleEditorial(
            article_id=child.id,
            record={
                "parent": {"id": art.id, "revision": data.revision, "voice": saved["voice"]},
                "media_kind": data.medium,
                "media_assets": sources,
            },
        )
    )
    editions_for_revision = {**editions.get(data.revision, {}), data.medium: child.id}
    save_record(
        db,
        art,
        art.updated_at,
        {**state, "media_editions": {**editions, data.revision: editions_for_revision}},
    )
    return {"article_id": child.id}


ROLE_KINDS = {"visual": {"image", "video"}, "voiceover": {"audio"}, "music": {"audio"}}
FILE_KINDS = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".mp4": "video",
    ".webm": "video",
    ".mp3": "audio",
    ".wav": "audio",
}


def production_edition(db, topic_id, article_id):
    article = db.get(Article, article_id)
    if article is None or article.topic_id != topic_id:
        raise HTTPException(404, "本项目没有这篇素材包")
    state = record(db, article_id)
    origin = state.get("parent") or {}
    master = db.get(Article, origin["id"]) if "id" in origin else None
    if (
        not master
        or master.topic_id != topic_id
        or origin.get("revision") not in record(db, master.id).get("revisions", {})
    ):
        raise HTTPException(409, "请先从当前项目的定稿生成素材包")
    if (
        article.status != "draft"
        or state.get("media_kind") not in ("video", "podcast")
        or state.get("rendered_from")
    ):
        raise HTTPException(409, "请选择可制作的视频或播客素材包草稿")
    return article, state


def _known_file(suffix, header):
    if suffix in (".jpg", ".jpeg"):
        return header.startswith(b"\xff\xd8\xff")
    if suffix == ".wav":
        return header.startswith(b"RIFF") and header[8:12] == b"WAVE"
    if suffix == ".webp":
        return header.startswith(b"RIFF") and header[8:12] == b"WEBP"
    if suffix == ".mp4":
        return header[4:8] == b"ftyp"
    if suffix == ".mp3":
        return header.startswith(b"ID3") or (
            len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0
        )
    return header.startswith(
        {".png": b"\x89PNG\r\n\x1a\n", ".gif": (b"GIF87a", b"GIF89a"), ".webm": b"\x1aE\xdf\xa3"}[
            suffix
        ]
    )


@router.post("/topics/{topic_id}/articles/{article_id}/media-inputs")
def add_media_input(
    topic_id: int,
    article_id: int,
    role: Annotated[Literal["visual", "music", "voiceover"], Form()],
    updated_at: Annotated[datetime, Form()],
    file: UploadFile,
    db: Session = Depends(get_session),
):
    art, state = production_edition(db, topic_id, article_id)
    name = Path((file.filename or "").replace("\\", "/")).name[:200]
    suffix = Path(name).suffix.lower()
    kind = FILE_KINDS.get(suffix)
    if kind not in ROLE_KINDS[role] or (role == "visual" and state["media_kind"] != "video"):
        raise HTTPException(422, "请选择与素材用途匹配的文件格式")
    if file.size and file.size > settings.agent_asset_max_bytes:
        raise HTTPException(413, "文件超过素材库单文件大小限制")
    if not _known_file(suffix, file.file.read(16)):
        raise HTTPException(422, "文件内容与所选格式不符")
    file.file.seek(0)
    with db.begin_nested():
        try:
            row = vaulted_media(
                db,
                art.id,
                file.file,
                suffix,
                kind=kind,
                source="user_upload",
                meta={"role": role, "name": name},
            )
        except AssetVaultError as exc:
            raise HTTPException(409, "未能写入审核素材库，请核对大小和目录权限") from exc
        duplicate = db.scalar(
            select(Asset).where(
                Asset.article_id == art.id,
                Asset.id != row.id,
                Asset.content_sha256 == row.content_sha256,
                Asset.meta["role"].as_string() == role,
            )
        )
        if duplicate:
            db.delete(row)
            return {"id": duplicate.id, "updated_at": art.updated_at}
        items = state.get("media_assets", [])
        sources = [
            *items,
            {
                "source_asset_id": row.id,
                "edition_asset_id": row.id,
                "kind": kind,
                "role": role,
                "file": f"{len(items) + 1:02d}{suffix}",
            },
        ]
        save_record(db, art, updated_at, {**state, "media_assets": sources})
    return {"id": row.id, "updated_at": art.updated_at}


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=79)
    desc: str = Field(min_length=1, max_length=249)
    tags: list[Annotated[str, Field(min_length=1, max_length=20)]] = Field(
        min_length=1, max_length=10
    )
    tid: int = Field(default=138, gt=0)


class RenderSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    updated_at: datetime
    visual: int | None = Field(default=None, gt=0)
    music: int | None = Field(default=None, gt=0)
    voiceover: int | None = Field(default=None, gt=0)
    fade: bool = True
    generate_music: bool = False
    submission: Submission | None = None


def _copy_input(db, art, asset_id, role, work):
    if asset_id is None:
        return None, None
    asset = db.get(Asset, asset_id)
    if not asset or asset.article_id != art.id or asset.asset_type not in ROLE_KINDS[role]:
        raise HTTPException(422, "所选素材不属于本稿或与用途不符")
    path = Path(asset.local_path)
    suffix = path.suffix.lower()
    if FILE_KINDS.get(suffix) != asset.asset_type:
        raise HTTPException(422, "素材格式暂不支持制作")
    local = work / (role + suffix)
    digest = sha256()
    total = 0
    if asset.storage_kind == "agent_vault_v1":
        opened = open_verified_vaulted_asset(
            VaultedAsset(asset.content_sha256, asset.size_bytes, path),
            vault_root=settings.agent_asset_vault_root,
            max_bytes=settings.agent_asset_max_bytes,
        )
        source = opened.handle
    else:
        from .main import _local_media

        path, _ = _local_media(asset)
        source = path.open("rb")
    with closing(source), local.open("xb") as dest:
        while data := source.read(1024 * 1024):
            total += len(data)
            if total > settings.agent_asset_max_bytes:
                raise HTTPException(413, "素材超过单文件大小限制")
            dest.write(data)
            digest.update(data)
    return local, {"id": asset.id, "sha256": digest.hexdigest()}


def _saved_production(db, edition, signature, completed):
    result = completed.get(signature)
    if result is None:
        return None
    child = db.get(Article, result["article_id"])
    if (
        child is None
        or child.topic_id != edition.topic_id
        or record(db, child.id).get("rendered_from") != edition.id
    ):
        raise HTTPException(409, "已制作成品的项目或来源发生变化，请核对")
    return result


@router.post("/topics/{topic_id}/articles/{article_id}/media-render")
def produce_media(
    topic_id: int, article_id: int, data: RenderSelection, db: Session = Depends(get_session)
):
    art, state = production_edition(db, topic_id, article_id)
    medium = state["media_kind"]
    if medium == "podcast" and data.visual:
        raise HTTPException(422, "请选择播客的配音和可选配乐")
    if data.music and data.generate_music:
        raise HTTPException(422, "请在上传配乐和本机合成配乐中选择一项")
    submission = None
    if medium == "video":
        default_tag = (art.topic.name.strip() or "创作记录")[:20]
        form = data.submission or Submission(
            title=art.title[:79],
            desc=(" ".join(art.body.split()) or art.title)[:249],
            tags=[default_tag],
        )
        if len(",".join(form.tags)) >= 200:
            raise HTTPException(422, "投稿标签合计需少于 200 字")
        submission = form.model_dump()
    elif data.submission:
        raise HTTPException(422, "投稿信息适用于视频素材包")
    if not data.voiceover and (not art.body.strip() or len(art.body) > 30000):
        raise HTTPException(422, "本机配音需要 1 到 30000 字的录制稿，也可以上传自己的录音")
    signature = None
    try:
        with TemporaryDirectory(prefix="ai-ops-production-") as folder:
            work = Path(folder)
            files, inputs = {}, {}
            for role in ROLE_KINDS:
                files[role], inputs[role] = _copy_input(db, art, getattr(data, role), role, work)
            options = {
                "revision": state["parent"]["revision"],
                "title": art.title,
                "body": art.body,
                "inputs": inputs,
                "fade": data.fade and medium == "video",
                "medium": medium,
                "generate_music": data.generate_music,
                "submission": submission,
            }
            signature = canonical_sha256(options)
            completed = state.get("renders", {})
            existing = _saved_production(db, art, signature, completed)
            if existing:
                return existing
            if art.updated_at != as_utc_naive(data.updated_at):
                raise HTTPException(409, "素材包已更新，请重新读取")
            output, cover, duration = render(
                work,
                medium=medium,
                title=submission["title"] if submission else art.title,
                body=art.body,
                background=files["music"],
                voiceover=files["voiceover"],
                visual=files["visual"],
                fade=options["fade"],
                generate_music=data.generate_music,
            )
            with db.begin_nested():
                fields = (
                    bilibili_article_fields(submission)
                    if submission
                    else {
                        "title": art.title,
                        "body": art.body,
                        "content_type": "audio",
                        "target_platforms": [],
                    }
                )
                child = Article(topic_id=art.topic_id, **fields)
                db.add(child)
                db.flush()
                assets = []
                for path, kind, role in (
                    (output, MEDIA_TYPES[medium], "render"),
                    (cover, "image", "cover"),
                ):
                    if path is None:
                        continue
                    with path.open("rb") as stream:
                        row = vaulted_media(
                            db,
                            child.id,
                            stream,
                            path.suffix,
                            kind=kind,
                            source="external_tool",
                            meta={"role": role, "name": path.name},
                        )
                    filename = BILIBILI_FILES[(kind, role)] if submission else "01.mp3"
                    assets.append(
                        {
                            "edition_asset_id": row.id,
                            "kind": kind,
                            "role": role,
                            "sha256": row.content_sha256,
                            "file": filename,
                        }
                    )
                result = {
                    "article_id": child.id,
                    "asset_id": assets[0]["edition_asset_id"],
                    "duration": duration,
                }
                db.add(
                    ArticleEditorial(
                        article_id=child.id,
                        record={
                            "parent": state["parent"],
                            "rendered_from": art.id,
                            "media_kind": medium,
                            "media_assets": assets,
                            "production": {
                                "inputs": inputs,
                                "duration": duration,
                                "fade": options["fade"],
                                "signature": signature,
                                "script": art.body,
                                "submission": submission,
                                "generate_music": data.generate_music,
                                "narration": "uploaded" if data.voiceover else "local_tts",
                            },
                        },
                    )
                )
                save_record(
                    db, art, data.updated_at, {**state, "renders": {**completed, signature: result}}
                )
    except HTTPException as exc:
        if exc.status_code == 409 and signature:
            db.expire_all()
            winner = _saved_production(
                db, art, signature, record(db, article_id).get("renders", {})
            )
            if winner:
                return winner
        raise
    except AssetVaultError as exc:
        raise HTTPException(409, "输入或成品素材的存储校验失败，请核对素材库") from exc
    except (ValueError, OSError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "本机媒体文件暂不可读写"
        raise HTTPException(422, message) from exc
    return result
