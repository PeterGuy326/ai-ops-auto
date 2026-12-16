"""Local review workflow and capability check for the official Douyin CLI."""

import asyncio
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import NamedTemporaryFile
from typing import Annotated
from enum import Enum

import typer
from sqlalchemy import select

from ..agent_contract.digest import canonical_sha256
from ..core.enums import AssetType, ContentType, Platform
from ..core.models import Account, Article, Asset, Topic
from ..core.schemas import ArticleIn, AssetRef, PublishContent

douyin_app = typer.Typer(help="抖音：核对官方 CLI、生成图文和视频预览、登记待审稿")


class Visibility(str, Enum):
    PRIVATE = "private"
    FRIENDS = "friends"
    PUBLIC = "public"


class MediaFormat(str, Enum):
    VIDEO = "video"
    CAROUSEL = "carousel"


def _fail(exc):
    typer.echo(str(exc), err=True)
    raise typer.Exit(1)


def _cli(*args):
    binary = shutil.which("douyin-open-cli")
    if not binary:
        local = Path.home() / ".local" / "bin" / "douyin-open-cli"
        if not local.is_file():
            raise ValueError("找不到官方 douyin-open-cli")
        binary = str(local)
    try:
        result = subprocess.run([binary, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=30, check=True, text=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("官方抖音 CLI 调用失败或超时") from exc
    return result.stdout


@douyin_app.command("cli-status")
def cli_status():
    """Check the installed CLI command surface and local auth without a login."""
    try:
        version = re.search(r"\b\d+\.\d+\.\d+\b", _cli("--version"))
        help_text = _cli("video", "--help").partition("Available Commands:")[2].partition("Flags:")[0]
        commands = re.findall(r"(?m)^  ([a-z][a-z-]*)\s{2,}", help_text)
        response = json.loads(_cli("auth", "status"))
        auth = response.get("data") if isinstance(response, dict) and response.get("ok") else None
        if not version or not commands or not isinstance(auth, dict):
            raise ValueError("无法识别官方 CLI 的版本、命令或登录状态")
        typer.echo(json.dumps({
            "version": version.group(),
            "video_commands": commands,
            "posting_command_listed": bool({"upload", "publish", "post", "create"}.intersection(commands)),
            "logged_in": auth.get("logged_in") is True,
        }, ensure_ascii=False))
    except (ValueError, TypeError) as exc:
        _fail(exc)


@douyin_app.command("prepare")
def prepare(
    out: Annotated[Path, typer.Option(help="新建的本地预览包目录")],
    article_id: Annotated[int | None, typer.Option(min=1)] = None,
    markdown: Annotated[Path | None, typer.Option(exists=True, dir_okay=False)] = None,
    topic_id: Annotated[int | None, typer.Option(min=1)] = None,
    evidence: Annotated[list[Path] | None, typer.Option(exists=True, dir_okay=False)] = None,
    narrate: Annotated[bool, typer.Option(help="使用本机中文语音生成配音")] = False,
):
    """Convert a Markdown file or a workbench article to a review pack."""
    from .douyin_pack import MAX_ARTICLE_CHARS, create_pack

    try:
        if (article_id is None) == (markdown is None):
            raise ValueError("请选择 --article-id 或 --markdown")
        if article_id is not None:
            from ..core.db import session_scope
            from .manager import get_article

            with session_scope() as session:
                source = get_article(session, article_id)
            if topic_id is not None and topic_id != source.topic_id:
                raise ValueError("原稿与指定项目不一致")
            title, body, topic_id = source.title, source.body, source.topic_id
            version = source.updated_at.isoformat()
        else:
            if markdown.stat().st_size > 4 * MAX_ARTICLE_CHARS:
                raise ValueError("原稿超过支持大小")
            body = markdown.read_text(encoding="utf-8-sig")
            title_match = re.match(r"^\s*#\s+([^\r\n]+)(?:\r?\n|$)", body)
            title = title_match[1].strip() if title_match else markdown.stem
            if title_match:
                body = body[title_match.end():]
            version = None
        pack = create_pack(out, title=title, body=body, article_id=article_id, version=version,
                           topic_id=topic_id, evidence=evidence or (), voice=narrate)
    except (LookupError, OSError, ValueError) as exc:
        _fail(exc)
    typer.echo(f"{out.resolve()} | {len(pack.carousel)} 张图文卡片 | {pack.duration_seconds:.1f} 秒视频")


def _read_pack(directory, medium):
    from .douyin_pack import Pack

    manifest = directory / "manifest.json"
    if manifest.stat().st_size > 65_536:
        raise ValueError("预览包清单过大")
    pack = Pack.model_validate_json(manifest.read_bytes())
    if medium == MediaFormat.CAROUSEL:
        expected = [f"carousel/{index:02d}.png" for index in range(1, len(pack.carousel) + 1)]
        if (directory / "carousel").is_symlink() or [asset.path for asset in pack.carousel] != expected:
            raise ValueError("图文与预览包的原顺序不符")
    elif pack.video.path != "video.mp4":
        raise ValueError("预览包没有可用的本地 video.mp4")
    return pack


def _store_media(source, digest, max_bytes):
    from ..config import settings
    from .douyin_pack import _sha256

    root = settings.douyin_open_api_asset_root.expanduser().resolve() / "douyin-packs"
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    if root.is_symlink():
        raise ValueError("抖音素材存储目录不能是符号链接")
    destination = root / f"{digest}{source.suffix}"
    if destination.is_symlink():
        raise ValueError("抖音素材存储文件不能是符号链接")
    if source.is_symlink() or not source.is_file() or not 0 < source.stat().st_size <= max_bytes:
        raise ValueError("素材超出抖音 API 允许的本地传输大小或文件规格")
    if _sha256(source) != digest:
        raise ValueError("素材与预览包的清单摘要不匹配")
    if not destination.exists():
        with NamedTemporaryFile(dir=root, delete=False) as output:
            temporary = Path(output.name)
            try:
                with source.open("rb") as original:
                    shutil.copyfileobj(original, output, length=1024 * 1024)
                output.flush()
                if _sha256(temporary) != digest:
                    raise ValueError("素材在登记期间发生变化")
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
    if not destination.is_file() or _sha256(destination) != digest:
        raise ValueError("本机存档文件与摘要不匹配")
    return destination


async def _stage_pack(pack, directory, account_id, visibility, medium=MediaFormat.VIDEO):
    from ..config import settings
    from ..core.db import session_scope
    from ..publishers.douyin_open_api import DOUYIN_IMAGE_MAX_BYTES, validate_content
    from ..runtime.account_lease import AccountOperationLease
    from .douyin_pack import source_digest
    from .manager import attach_asset, create_article, get_article

    if pack.topic_id is None:
        raise ValueError("请在生成 Markdown 预览包时指定工作台 --topic-id")
    private_status = {Visibility.PRIVATE: 1, Visibility.FRIENDS: 2, Visibility.PUBLIC: 0}[visibility]
    extra = {"douyin_private_status": private_status}
    carousel = medium == MediaFormat.CAROUSEL
    if not carousel:
        extra["douyin_cover_tsp"] = 0.8
    content_type = ContentType.IMAGE_TEXT if carousel else ContentType.VIDEO
    manifest = pack.carousel if carousel else [pack.video]
    digests = [asset.sha256 for asset in manifest]
    paths = [directory / asset.path for asset in manifest]
    issue = validate_content(PublishContent(
        title=pack.source.title, body=pack.caption,
        images=[str(path) for path in paths] if carousel else [],
        videos=[] if carousel else [str(path) for path in paths],
        content_type=content_type, extra=extra, douyin_review_sha256=digests,
    ))
    if issue:
        raise ValueError(issue)
    extra["_douyin_pack_order"] = canonical_sha256(digests)
    identity = canonical_sha256(pack.model_dump(mode="json"))
    async with AccountOperationLease(account_id, timeout_seconds=settings.account_operation_lock_timeout_seconds):
        with session_scope() as session:
            account = session.get(Account, account_id)
            if not account or account.platform != Platform.DOUYIN or account.topic_id != pack.topic_id:
                raise ValueError("请选择同项目已绑定的抖音账号")
            if session.get(Topic, pack.topic_id) is None:
                raise ValueError("预览包的项目不存在")
            if pack.source.article_id:
                original = get_article(session, pack.source.article_id)
                if (original.topic_id != pack.topic_id or original.updated_at.isoformat() != pack.source.version
                        or source_digest(original.title.strip(), original.body) != pack.source.sha256):
                    raise ValueError("原稿版本已变化，请按当前版本重新生成预览包")
            max_bytes = DOUYIN_IMAGE_MAX_BYTES if carousel else settings.douyin_open_api_max_video_bytes
            stored = [_store_media(path, digest, max_bytes) for path, digest in zip(paths, digests, strict=True)]
            existing = session.scalars(select(Article).join(Asset).where(
                Article.topic_id == pack.topic_id, Article.content_type == content_type,
                Asset.local_path == str(stored[0]),
                Asset.meta["douyin_pack"].as_string() == identity,
            )).all()
            for article in existing:
                if article.target_account_ids == [account_id] and article.extra == extra:
                    return article.id, article.status
            draft = create_article(session, ArticleIn(
                topic_id=pack.topic_id, title=pack.source.title, body=pack.caption,
                content_type=content_type, target_platforms=[Platform.DOUYIN],
                target_account_ids=[account_id], extra=extra,
            ))
            for path, digest in zip(stored, digests, strict=True):
                attach_asset(session, draft.id, AssetRef(
                    asset_type=AssetType.IMAGE if carousel else AssetType.VIDEO, local_path=str(path),
                    meta={"douyin_pack": identity, "douyin_pack_sha256": digest,
                          "source_article": pack.source.model_dump(exclude_none=True)},
                ))
            return draft.id, draft.status


@douyin_app.command("stage")
def stage(
    pack: Annotated[Path, typer.Option(exists=True, file_okay=False)],
    account_id: Annotated[int, typer.Option(min=1)],
    visibility: Annotated[Visibility, typer.Option()] = Visibility.PRIVATE,
    media_format: Annotated[MediaFormat, typer.Option("--format")] = MediaFormat.VIDEO,
):
    """Register a carousel or video as a new workbench draft."""
    try:
        manifest = _read_pack(pack, media_format)
        draft_id, status = asyncio.run(_stage_pack(manifest, pack, account_id, visibility, media_format))
    except (LookupError, OSError, ValueError) as exc:
        _fail(exc)
    typer.echo(json.dumps({"article_id": draft_id, "status": status, "visibility": visibility},
                          ensure_ascii=False))
