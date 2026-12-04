"""FastAPI 入口 — 编排层对外接口。

设计原则：路由只做转译 + 调 service 层，不写业务逻辑。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import re
from typing import Optional

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.exc import IntegrityError
from starlette.middleware.base import BaseHTTPMiddleware

from ..accounts import manager as account_mgr
from ..observability import init_observability
from .auth import (
    UIAuthMiddleware,
    UI_SESSION_COOKIE,
    UI_SESSION_MAX_AGE_SECONDS,
    ui_csrf_token,
    api_key_dev_mode,
    api_keys_match,
    clear_ui_session_cookie,
    create_ui_session_cookie,
    require_local_admin_browser,
    require_api_key,
    set_ui_session_cookie,
    validate_ui_session_cookie,
    verify_ui_csrf,
)
from ..content import manager as content_mgr
from ..core.enums import ArticleStatus, ContentType, JobStatus, Platform
from ..core.models import Account, Article, Asset, EditionExport, PublishJob, Topic
from ..core.schemas import (
    AccountIn,
    AccountOut,
    AccountUpdate,
    ArticleIn,
    ArticleOut,
    DraftEdit,
    JobOut,
    TopicIn,
    TopicOut,
    TopicStats,
    TopicUpdate,
)
from ..im.routes import router as reference_router
from ..scheduler.worker import execute_job
from .profile import router as profile_router
from .personal_im import router as im_router
from .agent_v1 import router as agent_v1_router
from .creator_connections import router as creator_connections_router
from .media_packages import router as media_packages_router
from .tiktok_inbox import router as tiktok_inbox_router
from .dependencies import get_session
from .news_sources import check_project, router as news_sources_router
from .personal_editorial import router as personal_editorial_router
from .voice_studio import router as voice_studio_router
from .publication_evidence import router as publication_evidence_router
from .project_writing import router as project_writing_router
from .remote_creator import creator_remote_lifespan, router as remote_creator_router
from .story_angles import router as story_angles_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Task G · 可观测性必须最先初始化，确保后续 init_db / queue 的日志走结构化通道
    try:
        init_observability()
    except Exception as e:
        # observability 自身炸了不能阻塞主启动；裸 print 兜底（此时日志可能未就绪）
        import sys

        print(f"[startup] observability init failed (swallowed): {e}", file=sys.stderr)

    # === DEPLOY-CHECK · 启动期非阻塞自检 ===
    # 底层逻辑：生产环境最常见的"启动起来但配错了"——FERNET_KEY/API_KEY 没设——
    # 不能 raise（会让 dev / pytest 全废，运维也没机会进容器排查），
    # 但必须显眼 log 提示，否则运维不知道。结构化日志已就绪，warning 级别能进 ELK。
    try:
        from ..config import settings as _deploy_settings
        from ..observability import get_logger as _deploy_get_logger

        _deploy_logger = _deploy_get_logger("ai_ops.deploy_check")
        if not (_deploy_settings.fernet_key or "").strip():
            _deploy_logger.error(
                "[DEPLOY-CHECK] FERNET_KEY 未设置！cookies/凭证加密依赖此密钥，"
                "生产环境必须通过 env FERNET_KEY=... 注入。生成命令："
                "python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
            )
        if not (_deploy_settings.api_key or "").strip():
            if _deploy_settings.legacy_dev_auth_bypass:
                _deploy_logger.warning(
                    "[DEPLOY-CHECK] API_KEY 未设置且显式启用了 loopback dev bypass；"
                    "legacy 受保护路由当前允许本机匿名访问。"
                )
            else:
                _deploy_logger.warning(
                    "[DEPLOY-CHECK] API_KEY 未设置；legacy 受保护路由默认 fail closed。"
                    "如需管理 API/UI，请配置强随机 API_KEY。"
                )
        if not (_deploy_settings.feishu_webhook_url or "").strip():
            _deploy_logger.warning(
                "[DEPLOY-CHECK] FEISHU_WEBHOOK_URL 未设置 —— 失败/风控告警不会通知，"
                "运维变盲人。建议配上群机器人 webhook（详见 docs/deployment.md §8.2）"
            )
    except Exception as _deploy_err:
        # 自检自己炸了绝不能阻塞启动 —— 裸 print 兜底
        import sys as _sys

        print(f"[DEPLOY-CHECK] self-check failed (swallowed): {_deploy_err}", file=_sys.stderr)

    # === SCHEMA-CHECK · 启动硬闸门 ===
    # API 只在 DB 已到 Alembic head 时启动。生产由 entrypoint 先执行安全初始化；
    # dev 可设 AUTO_UPGRADE_DB=true，复用同一条安全升级路径。未知/部分匹配的
    # 无版本业务库会被拒绝，绝不再用 create_all 掩盖漂移后继续提供服务。
    from ..core.db import require_database_at_head as _require_database_at_head
    from ..observability import get_logger as _schema_get_logger

    _schema_logger = _schema_get_logger("ai_ops.schema_check")
    try:
        _schema_result = _require_database_at_head()
    except Exception:
        _schema_logger.exception(
            "[SCHEMA-CHECK] database is not safely at Alembic head; API startup refused"
        )
        raise
    if _schema_result["attempted"]:
        _schema_logger.warning(
            "[SCHEMA-CHECK] schema 已安全初始化/升级 %s -> %s (%s)",
            _schema_result["from_rev"],
            _schema_result["to_rev"],
            _schema_result["reason"],
        )
    else:
        _schema_logger.info(
            "[SCHEMA-CHECK] schema 与 code 对齐 (rev=%s)",
            _schema_result["to_rev"],
        )

    # Persisted creator grants, like configured v1 principals, disable anonymous legacy admin.
    if api_key_dev_mode():
        from ..core.db import session_scope
        from ..core.models import CreatorConnection
        from ..config import settings
        with session_scope() as db:
            active = db.scalar(select(CreatorConnection.id).where(CreatorConnection.revoked_at.is_(None)).limit(1))
        if active is not None:
            settings.legacy_dev_auth_bypass = False
            _schema_logger.warning("创作连接已启用；管理工作台需配置 API_KEY")

    # Web 进程只负责控制面。APScheduler、持久任务恢复和周期任务由
    # 唯一的 `ai-ops worker` 进程持有，避免 Gunicorn/Uvicorn 多 worker 重复注册。
    async with creator_remote_lifespan(app):
        yield
    from ..content.wechat_archive import close_windows
    await close_windows()


app = FastAPI(title="ai-ops-auto", version="0.1.0", lifespan=lifespan)
app.include_router(agent_v1_router)
app.include_router(im_router)
app.include_router(profile_router)
app.include_router(creator_connections_router)
app.include_router(remote_creator_router)
app.include_router(media_packages_router)
app.include_router(tiktok_inbox_router)
app.include_router(news_sources_router)
app.include_router(personal_editorial_router)
app.include_router(voice_studio_router)
app.include_router(publication_evidence_router)
app.include_router(project_writing_router)
app.include_router(story_angles_router)
app.include_router(reference_router)


async def desktop_app(scope, receive, send):
    """Only the explicitly loopback-bound desktop launcher uses this entry point."""
    if scope["type"] == "http":
        if scope["path"] == "/admin/session/local":
            scope.setdefault("state", {})["desktop_login"] = True
        elif scope["method"] in {"GET", "HEAD"} and scope["path"] in {"/admin", "/admin/", "/admin/index.html"}:
            # Orca can open a second local port which forwards to this listener.
            # Move the document to its real origin before the browser starts login.
            request = Request(scope)
            listener, port = scope["server"]
            alias = re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})",
                                 request.headers.get("host", ""), re.IGNORECASE)
            if alias and int(alias[1]) != port and listener in {"127.0.0.1", "::1"}:
                host = "[::1]" if listener == "::1" else listener
                url = request.url.replace(netloc=f"{host}:{port}", path="/admin/")
                response = RedirectResponse(str(url), status_code=307, headers={"Cache-Control": "no-store"})
                await response(scope, receive, send)
                return
    await app(scope, receive, send)


class StripApiPrefixMiddleware(BaseHTTPMiddleware):
    """让 /api/* 路径在内部 dispatch 时等同于 /*。

    意义：前端不论 dev（vite proxy）还是 prod（StaticFiles serve），
    fetch /api/topics 都能命中现有的 @app.get("/topics") 路由。
    """

    async def dispatch(self, request, call_next):
        path = request.scope.get("path", "")
        if path in {"/admin/api/im/send", "/admin/api/im/messages", "/admin/api/profile"}:
            request.state.admin_browser = True
            request.scope["path"] = path.removeprefix("/admin/api")
            request.scope["raw_path"] = request.scope["path"].encode("utf-8")
        elif path.startswith("/admin/api/"):
            resource = path.removeprefix("/admin/api/")
            if resource.split("/", 1)[0] not in {"topics", "articles", "accounts", "jobs", "health", "news", "local-agents", "references"}:
                return JSONResponse({"detail": "未知管理接口"}, status_code=404)
            request.state.admin_browser = True
            request.scope["path"] = "/" + resource
            request.scope["raw_path"] = request.scope["path"].encode("utf-8")
        elif path.startswith("/api/"):
            request.scope["path"] = path[4:]
            request.scope["raw_path"] = request.scope["path"].encode("utf-8")
        # The deployed reference collector authenticates with X-API-Key.
        # Scoped assistant and mobile bearers use the personal inbox.
        if request.scope["path"] == "/im/inbound" and request.method == "POST":
            if request.headers.get("authorization"):
                request.scope["path"] = "/personal-im/inbound"
                request.scope["raw_path"] = b"/personal-im/inbound"
            elif not request.headers.get("x-api-key"):
                return JSONResponse({"detail": "missing inbox credentials"}, status_code=401)
        return await call_next(request)


app.add_middleware(StripApiPrefixMiddleware)
app.add_middleware(UIAuthMiddleware)

_templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

@app.get("/admin/session")
def admin_session(request: Request):
    if api_key_dev_mode(request):
        return JSONResponse({"csrf": ""}, headers={"Cache-Control": "no-store"})
    session = validate_ui_session_cookie(request.cookies.get("ai_ops_admin_session"))
    if not session:
        raise HTTPException(401, "请输入管理密钥")
    return JSONResponse({"csrf": ui_csrf_token(session)}, headers={"Cache-Control": "no-store"})


@app.post("/admin/session", dependencies=[Depends(require_api_key)])
@app.post("/admin/session/local", dependencies=[Depends(require_local_admin_browser)])
def admin_login(request: Request):
    if api_key_dev_mode(request):
        return admin_session(request)
    token = create_ui_session_cookie()
    response = JSONResponse(
        {"csrf": ui_csrf_token(validate_ui_session_cookie(token))},
        headers={"Cache-Control": "no-store"},
    )
    response.set_cookie(
        "ai_ops_admin_session", token, path="/admin", secure=True, httponly=True,
        samesite="strict", max_age=UI_SESSION_MAX_AGE_SECONDS,
    )
    return response


# Mount React build 产物（如果有）
_FRONTEND_DIST = Path(__file__).parent.parent.parent.parent / "frontend" / "dist"
if _FRONTEND_DIST.exists():
    app.mount("/admin", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="admin")


# ---------------- Topics ----------------


@app.post("/topics", response_model=TopicOut, dependencies=[Depends(require_api_key)])
def api_create_topic(data: TopicIn, s: Session = Depends(get_session)):
    try:
        return content_mgr.create_topic(s, data)
    except IntegrityError:
        raise HTTPException(409, "项目名称已存在") from None


@app.get("/topics", response_model=list[TopicStats], dependencies=[Depends(require_api_key)])
def api_list_topics(s: Session = Depends(get_session)):
    """带 account_count / article_count 统计的 topic 列表。

    兼容性：响应体在原 TopicOut 基础上**新增**统计字段，删除了 `persona`（前端列表不用）。
    若前端需要完整字段，请用 `GET /topics/{id}` 获取单条（留为 P5+ 增量，目前没有）。
    """
    return content_mgr.list_topic_stats(s)


@app.patch("/topics/{topic_id}", response_model=TopicOut, dependencies=[Depends(require_api_key)])
def api_update_topic(topic_id: int, data: TopicUpdate, s: Session = Depends(get_session)):
    try:
        return content_mgr.update_topic(s, topic_id, data)
    except IntegrityError:
        raise HTTPException(409, "项目名称已存在") from None
    except ValueError as e:
        raise HTTPException(404, str(e))


# ---------------- Articles ----------------


@app.get("/news/login-options", dependencies=[Depends(require_api_key)])
def news_login_options():
    from ..news.connections import login_options

    return login_options()


@app.get("/news/desk", dependencies=[Depends(require_api_key)])
def news_desk(topic_id: int | None = None, db: Session = Depends(get_session)):
    from ..news.desk import snapshot
    if topic_id is not None:
        from ..news import project_news
        return project_news.snapshot(check_project(db, topic_id), db)
    return snapshot()


@app.get("/news/team", dependencies=[Depends(require_api_key)])
def news_team(topic_id: int | None = None, db: Session = Depends(get_session)):
    from ..news.team import view
    if topic_id is not None:
        return view(check_project(db, topic_id))
    return view()


@app.get("/news/github", dependencies=[Depends(require_api_key)])
def news_github(topic_id: int | None = None, db: Session = Depends(get_session)):
    from ..news.github_ops import snapshot
    if topic_id is not None:
        return snapshot(check_project(db, topic_id))
    return snapshot()


@app.post("/news/github/sync", dependencies=[Depends(require_api_key)])
def sync_news_github(topic_id: int | None = None, db: Session = Depends(get_session)):
    import sqlite3
    from ..news.github_ops import GitHubError, sync

    try:
        if topic_id is not None:
            return sync(topic_id=check_project(db, topic_id))
        return sync()
    except GitHubError as exc:
        raise HTTPException(503, str(exc)) from exc
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc):
            raise HTTPException(409, "GitHub 数据正在同步") from exc
        raise


@app.post("/news/team/sync", dependencies=[Depends(require_api_key)])
def sync_news_team(topic_id: int | None = None, db: Session = Depends(get_session)):
    import sqlite3
    from ..news.orca import OrcaUnavailable
    from ..news.team import sync

    try:
        if topic_id is not None:
            from ..news import project_news
            return project_news.sync_handoffs(check_project(db, topic_id))
        return sync()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OrcaUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc):
            raise HTTPException(409, "选题正在处理，请稍后同步") from exc
        raise


def legacy_news_only(topic_id: int | None = None):
    if topic_id is not None:
        raise HTTPException(422, "该入口属于旧科技工作流，请使用当前项目的工作台")


@app.get("/news/editorial-line", dependencies=[Depends(require_api_key), Depends(legacy_news_only)])
def news_editorial_line():
    """The content line and every pipeline package's verdict against it."""
    from ..news.editorial_line import summary

    return summary()


@app.post("/news/editorial-line", dependencies=[Depends(require_api_key), Depends(legacy_news_only)])
def news_editorial_line_save(body: dict):
    """Replace the content line. Verdicts made against the old line go stale automatically."""
    from ..news.editorial_line import LINE_FILE, line_hash, summary
    from ..news.series import targets

    text = body.get("line")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(422, "路线内容不能为空")
    if len(text) > 20000:
        raise HTTPException(422, "路线内容过长")
    try:
        targets(text)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    LINE_FILE.write_text(text, encoding="utf-8")
    return {**summary(), "saved_line_hash": line_hash()}


@app.post("/news/editorial-line/review", dependencies=[Depends(require_api_key), Depends(legacy_news_only)])
async def news_editorial_line_review():
    """Judge every pipeline package against the line. One click, one pass."""
    from ..news.editorial_line import review_all

    try:
        return await review_all(only_stale=False)
    except (OSError, RuntimeError, TimeoutError) as exc:
        raise HTTPException(503, "路线审查未完成，请检查本机模型连接后重试") from exc


@app.post("/news/scan", dependencies=[Depends(require_api_key)])
async def news_scan(topic_id: int | None = None, db: Session = Depends(get_session)):
    from ..news.workflow import scan
    if topic_id is not None:
        from ..news import project_news
        return await project_news.scan(check_project(db, topic_id), session=db)
    _, errors = await scan(168)
    return {"errors": errors}


@app.post("/news/analysis", dependencies=[Depends(require_api_key), Depends(legacy_news_only)])
async def news_analysis():
    from datetime import UTC, datetime
    from ..news.desk import period_start
    from ..news.editorial import analyze

    try:
        return await analyze(7, since=period_start(7, datetime.now(UTC)))
    except (OSError, RuntimeError, TimeoutError) as exc:
        raise HTTPException(503, "Pi 复盘未完成，请检查本机模型连接后重试") from exc


@app.get("/articles", response_model=list[ArticleOut], dependencies=[Depends(require_api_key)])
def api_list_articles(
    limit: int = 100,
    topic_id: Optional[int] = None,
    before_id: Optional[int] = None,
    s: Session = Depends(get_session),
):
    return content_mgr.list_articles(s, limit=limit, topic_id=topic_id, before_id=before_id)


@app.post("/articles", response_model=ArticleOut, dependencies=[Depends(require_api_key)])
def api_create_article(data: ArticleIn, s: Session = Depends(get_session)):
    return content_mgr.create_article(s, data)


@app.get("/articles/{article_id}", response_model=ArticleOut, dependencies=[Depends(require_api_key)])
def api_get_article(article_id: int, s: Session = Depends(get_session)):
    try:
        return content_mgr.get_article(s, article_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.patch("/articles/{article_id}", response_model=ArticleOut, dependencies=[Depends(require_api_key)])
def api_edit_draft(article_id: int, data: DraftEdit, s: Session = Depends(get_session)):
    try:
        return content_mgr.edit_draft(s, article_id, data)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/articles/{article_id}/platform-draft", dependencies=[Depends(require_api_key)])
async def open_archived_wechat_draft(article_id: int, s: Session = Depends(get_session)):
    from ..content.wechat_archive import open_draft

    art = s.get(Article, article_id)
    ref = (art.extra or {}).get("platform_archive", {}) if art else {}
    if not art or "wechat_mp" not in art.target_platforms or ref.get("kind") != "draft" or not ref.get("wx_id"):
        raise HTTPException(404, "找不到对应的公众号草稿")
    account = s.get(Account, ref.get("account_id"))
    if not account or account.platform != "wechat_mp":
        raise HTTPException(409, "请先连接对应的公众号")
    profile = account_mgr.get_credential(s, account.id).get("profile_dir")
    if not profile:
        raise HTTPException(409, "请先连接对应的公众号")
    try:
        await open_draft(profile, ref["account"], ref["wx_id"], ref["index"], ref["original_title"])
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"opened": True}


def _media_type(asset: Asset, path: Path) -> str:
    media_types = {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
        ".webp": "image/webp", ".gif": "image/gif", ".mp4": "video/mp4",
        ".webm": "video/webm", ".mp3": "audio/mpeg", ".wav": "audio/wav",
    }
    mime = media_types.get(path.suffix.lower())
    if not mime or mime.split("/")[0] != asset.asset_type:
        raise HTTPException(404, "该素材没有可用的本地预览")
    return mime


def _local_media(asset: Asset) -> tuple[Path, str]:
    from ..config import settings

    path = Path(asset.local_path).resolve()
    roots = (settings.data_dir / "outputs", settings.data_dir / "assets")
    if not any(path.is_relative_to(root.resolve()) for root in roots) or not path.is_file():
        raise HTTPException(404, "该素材没有可用的本地预览")
    return path, _media_type(asset, path)


def _open_vault_media(asset: Asset):
    from ..agent_contract.assets import AssetVaultError, VaultedAsset, open_verified_vaulted_asset
    from ..config import settings

    try:
        return open_verified_vaulted_asset(
            VaultedAsset(asset.content_sha256, asset.size_bytes, Path(asset.local_path)),
            vault_root=settings.agent_asset_vault_root, max_bytes=settings.agent_asset_max_bytes,
        )
    except AssetVaultError:
        raise HTTPException(409, "素材完整性校验失败") from None


def _vault_media_response(asset: Asset):
    from fastapi.responses import StreamingResponse
    from starlette.background import BackgroundTask

    mime = _media_type(asset, Path(asset.local_path))
    opened = _open_vault_media(asset)
    def chunks():
        try:
            yield from iter(lambda: opened.handle.read(256 * 1024), b"")
        finally:
            opened.close()
    return StreamingResponse(chunks(), media_type=mime, background=BackgroundTask(opened.close),
                             headers={"Cache-Control": "private, no-store", "Content-Length": str(opened.size_bytes),
                                      "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"})


@app.get("/articles/{article_id}/assets/{asset_id}", dependencies=[Depends(require_api_key)])
def api_article_asset(article_id: int, asset_id: int, s: Session = Depends(get_session)):
    asset = s.get(Asset, asset_id)
    if asset is None or asset.article_id != article_id:
        raise HTTPException(404, "稿件素材不存在")
    if asset.storage_kind == "agent_vault_v1":
        return _vault_media_response(asset)
    path, mime = _local_media(asset)
    return FileResponse(path, media_type=mime, headers={
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })


def _news_package_dir(article: Article) -> Path | None:
    from ..config import settings

    news = (article.extra or {}).get("_tech_news")
    package = news.get("package") if isinstance(news, dict) else None
    if not isinstance(package, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{20}-[0-9a-f]{10}", package):
        return None
    root = (settings.data_dir / "outputs" / "tech-news").resolve()
    directory = root / package
    return directory if directory.resolve() == directory and directory.is_dir() else None


def _package_cover(article: Article) -> Path | None:
    directory = _news_package_dir(article)
    if directory is None:
        return None
    for name in ("editorial-cover.jpg", "cover.jpg"):
        path = (directory / name).resolve()
        if path.parent == directory and path.is_file():
            return path
    return None


def _presenter_directory(article: Article | None) -> Path | None:
    from ..news.workflow import load

    if article is None or article.content_type != "video":
        return None
    directory = _news_package_dir(article)
    if directory is None or article.extra["_tech_news"].get("edition") != "video":
        return None
    manifest = directory / "manifest.json"
    if not manifest.is_file() or manifest.is_symlink():
        return None
    record = load(manifest)
    if record.get("drafts", {}).get("video") != article.id or not record.get("approval", {}).get("decided_at"):
        return None
    original = directory / "briefing.mp4"
    if original.is_symlink() or not original.is_file():
        return None
    if any(a.asset_type == "video" and Path(a.local_path).resolve() == original for a in article.assets):
        return directory
    return None


@app.get("/articles/{article_id}/presenter/status", dependencies=[Depends(require_api_key)])
def api_presenter_status(article_id: int, s: Session = Depends(get_session)):
    from ..news.presenter import current

    article = s.get(Article, article_id)
    if article is None:
        raise HTTPException(404, "稿件不存在")
    directory = _presenter_directory(article)
    return {"available": directory is not None, "ready": bool(directory and current(directory))}


@app.post("/articles/{article_id}/presenter", dependencies=[Depends(require_api_key)])
def api_make_presenter(article_id: int, s: Session = Depends(get_session)):
    import sqlite3
    import subprocess
    from playwright.sync_api import Error as BrowserError
    from ..news.presenter import render

    article = s.get(Article, article_id)
    directory = _presenter_directory(article)
    if directory is None or article.status != ArticleStatus.DRAFT:
        raise HTTPException(409, "请选择已有获准讲解视频的本地草稿")
    try:
        render(directory)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc):
            raise HTTPException(409, "该视频正在生成，请稍后刷新") from exc
        raise
    except (ValueError, OSError, subprocess.SubprocessError, BrowserError) as exc:
        raise HTTPException(503, "数字人版生成失败，请核对本机 Chrome、FFmpeg 和原视频后重试") from exc
    return {"available": True, "ready": True}


@app.get("/articles/{article_id}/presenter/video", dependencies=[Depends(require_api_key)])
def api_presenter_video(article_id: int, s: Session = Depends(get_session)):
    from ..news.presenter import current

    directory = _presenter_directory(s.get(Article, article_id))
    if directory is None or not current(directory):
        raise HTTPException(404, "数字人版尚未生成")
    return FileResponse(directory / "presenter.mp4", media_type="video/mp4", headers={
        "Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff",
    })


@app.get("/articles/{article_id}/cover", dependencies=[Depends(require_api_key)])
def api_article_cover(article_id: int, s: Session = Depends(get_session)):
    article = s.get(Article, article_id)
    if article is None:
        raise HTTPException(404, "稿件不存在")
    path = _package_cover(article)
    mime = "image/jpeg"
    if path is None:
        for asset in article.assets:
            if asset.asset_type == "image":
                try:
                    if asset.storage_kind == "agent_vault_v1":
                        return _vault_media_response(asset)
                    path, mime = _local_media(asset)
                    break
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
    if path is None:
        raise HTTPException(404, "该稿件暂无可预览的封面")
    return FileResponse(path, media_type=mime, headers={
        "Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })


@app.post("/articles/{article_id}/exports/{account_id}", dependencies=[Depends(require_api_key)])
def export_edition(article_id: int, account_id: int, version: str, s: Session = Depends(get_session)):
    from datetime import datetime
    from ..core.time import as_utc_naive

    art = s.get(Article, article_id)
    account = s.get(Account, account_id)
    if not art or not account or account.topic_id != art.topic_id or account.platform not in art.target_platforms:
        raise HTTPException(409, "目标账号不属于本项目或平台")
    try:
        expected = as_utc_naive(datetime.fromisoformat(version))
    except ValueError:
        raise HTTPException(422, "稿件版本无效") from None
    if expected != art.updated_at:
        raise HTTPException(409, "稿件已修改，请刷新后导出")
    response = download_article(article_id, s)
    s.add(EditionExport(article_id=art.id, account_id=account.id, title=art.title, version=art.updated_at))
    return response


@app.get("/topics/{topic_id}/exports", dependencies=[Depends(require_api_key)])
def project_exports(topic_id: int, s: Session = Depends(get_session)):
    rows = s.scalars(select(EditionExport).join(Article, Article.id == EditionExport.article_id)
                     .where(Article.topic_id == topic_id).order_by(EditionExport.id.desc()))
    return [{"id": r.id, "article_id": r.article_id, "account_id": r.account_id, "title": r.title,
             "version": r.version, "created_at": r.created_at} for r in rows]


@app.get("/articles/{article_id}/download", dependencies=[Depends(require_api_key)])
def download_article(article_id: int, s: Session = Depends(get_session)):
    import json
    from contextlib import closing
    from shutil import copyfileobj
    from tempfile import TemporaryFile
    from zipfile import ZipFile
    from fastapi.responses import StreamingResponse
    from starlette.background import BackgroundTask

    article = s.get(Article, article_id)
    if article is None:
        raise HTTPException(404, "稿件不存在")
    assets = []
    archive = TemporaryFile()
    try:
        with ZipFile(archive, "w") as bundle:
            from ..content.media_packages import export_asset_names, write_media_files
            try:
                medium = write_media_files(bundle, s, article)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            bundle.writestr("正文.txt", f"{article.title}\n\n{article.body}\n".encode("utf-8-sig"))
            if "wechat_mp" in (article.target_platforms or []):
                from html import escape
                from ..publishers.article_projection import article_projection
                from ..publishers.base import AgentContractRendererUnavailable
                from ..core.schemas import PublishContent

                paragraphs = "".join(
                    '<p style="margin:0 0 16px">' + escape(block).replace("\n", "<br>") + "</p>"
                    for block in article.body.split("\n\n")
                )
                try:
                    projection = article_projection(PublishContent(
                        title=article.title, body=article.body, content_type=article.content_type,
                    ))
                    paragraphs = projection["body_html"]
                except AgentContractRendererUnavailable:
                    pass  # Unsupported markup remains readable as escaped text.
                pictures = "".join(
                    f'<img style="max-width:100%" src="{i:02d}{Path(a.local_path).suffix.lower()}" alt="">'
                    for i, a in enumerate(article.assets, 1) if a.asset_type == "image"
                )
                bundle.writestr("公众号排版稿.html", '<!doctype html><meta charset="utf-8"><article style="font:16px/1.9 sans-serif">'
                                + "<h1>" + escape(article.title) + "</h1>" + paragraphs + pictures + "</article>")
            if "github_pages" in (article.target_platforms or []) and medium != "blog":
                bundle.writestr("article.md", f"# {article.title}\n\n{article.body}\n")
            if "bilibili" in (article.target_platforms or []) and article.content_type == ContentType.VIDEO:
                extra = article.extra or {}
                bundle.writestr("投稿信息.json", json.dumps({"title": article.title, "desc": article.body,
                                "tags": extra.get("tags", []), "tid": extra.get("bilibili_tid")}, ensure_ascii=False))
            names = export_asset_names(s, article) if medium == "video" else {}
            for position, asset in enumerate(article.assets, 1):
                filename = names.get(asset.id) or f"{position:02d}{Path(asset.local_path).suffix.lower()}"
                if asset.storage_kind == "agent_vault_v1":
                    _media_type(asset, Path(asset.local_path))
                    with closing(_open_vault_media(asset)) as opened:
                        with bundle.open(filename, "w") as target:
                            copyfileobj(opened.handle, target)
                else:
                    path, _ = _local_media(asset)
                    bundle.write(path, filename)
                    assets.append(path)
            cover = _package_cover(article)
            if cover is not None and cover not in assets:
                bundle.write(cover, "封面.jpg")
            directory = _presenter_directory(article)
            if directory is not None:
                from ..news.presenter import current
                if current(directory):
                    bundle.write(directory / "presenter.mp4", "数字人版.mp4")
        size = archive.tell()
        archive.seek(0)
        return StreamingResponse(
            iter(lambda: archive.read(256 * 1024), b""), media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="draft-{article_id}.zip"',
                     "Content-Length": str(size), "Cache-Control": "private, no-store",
                     "X-Content-Type-Options": "nosniff"},
            background=BackgroundTask(archive.close),
        )
    except BaseException:
        archive.close()
        raise


@app.post(
    "/articles/{article_id}/transition",
    response_model=ArticleOut,
    dependencies=[Depends(require_api_key)],
)
def api_transition_article(
    article_id: int,
    target: ArticleStatus,
    s: Session = Depends(get_session),
):
    try:
        return content_mgr.transition_status(s, article_id, target)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ---------------- 素材分发中台（审核 → 按账号分发 → 留痕）----------------


def _job_out(j: PublishJob) -> JobOut:
    return JobOut(
        id=j.id,
        article_id=j.article_id,
        topic_id=j.article.topic_id if j.article is not None else None,
        account_id=j.account_id,
        platform=j.platform,
        status=j.status,
        attempts=j.attempts,
        title=j.article.title if j.article else "",
        visibility=content_mgr.receipt_visibility(j),
        backfill=bool(j.article and (j.article.extra or {}).get("backfill")),
        needs_review=bool((j.raw_response or {}).get("outcome_uncertain")) and content_mgr.receipt_visibility(j) == "unconfirmed",
        platform_post_id=j.platform_post_id,
        platform_url=j.platform_url,
        error=j.error,
        scheduled_at=j.scheduled_at,
        started_at=j.started_at,
        finished_at=j.finished_at,
    )


@app.post(
    "/articles/{article_id}/approve",
    response_model=ArticleOut,
    dependencies=[Depends(require_api_key)],
)
def api_approve_article(article_id: int, s: Session = Depends(get_session)):
    """人工审核通过：DRAFT(待审) → READY(可分发)。"""
    from ..content import distributor

    try:
        art = distributor.approve(s, article_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return content_mgr._to_article_out(art)


@app.post(
    "/articles/{article_id}/distribute",
    response_model=list[JobOut],
    dependencies=[Depends(require_api_key)],
)
def api_distribute_article(
    article_id: int,
    account_ids: Optional[list[int]] = None,
    s: Session = Depends(get_session),
):
    """把审过的素材按账号扇出成分发记录（PublishJob）。

    - 仅 READY 素材可分发（DRAFT 会 400，防误直发）。
    - account_ids 为空 → 按素材 target_platforms 自动选号。
    - 真发布由 scheduler.worker 消费（含风控闭环），本接口只建记录。
    """
    from ..content import distributor

    try:
        jobs = distributor.distribute(s, article_id, account_ids=account_ids)
    except ValueError as e:
        raise HTTPException(400, str(e))
    # 分发→真发布接线：排期自动执行（jitter/风控/夜间保护复用）
    from ..scheduler.worker import schedule_job_runs

    schedule_job_runs(jobs)
    return [_job_out(j) for j in jobs]


@app.get(
    "/accounts/{account_id}/jobs",
    response_model=list[JobOut],
    dependencies=[Depends(require_api_key)],
)
def api_account_jobs(account_id: int, limit: int = 100, s: Session = Depends(get_session)):
    """按个人账号查全部分发记录（含历史回填，留痕）。"""
    from ..content import distributor

    return [_job_out(j) for j in distributor.list_account_jobs(s, account_id, limit=limit)]


@app.post(
    "/accounts/{account_id}/import-published",
    response_model=list[JobOut],
    dependencies=[Depends(require_api_key)],
)
def api_import_published(
    account_id: int,
    posts: list[dict],
    s: Session = Depends(get_session),
):
    """回填该账号「历史/手动已发」内容，纳入按账号管理 + 喂查重。

    posts 每项：{title, content_type?, body?, platform_url?, platform_post_id?, published_at?}。
    幂等：同账号 + 同 platform_post_id/url 不重复导入。
    """
    from ..content import distributor

    try:
        jobs = distributor.import_published_bulk(s, account_id, posts)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return [_job_out(j) for j in jobs]


# ---------------- Accounts ----------------


@app.post("/accounts", response_model=AccountOut, dependencies=[Depends(require_api_key)])
def api_create_account(data: AccountIn, s: Session = Depends(get_session)):
    try:
        return account_mgr.create_account(s, data)
    except IntegrityError:
        raise HTTPException(409, "此平台账号标识已登记") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get("/accounts", response_model=list[AccountOut], dependencies=[Depends(require_api_key)])
def api_list_accounts(
    platform: Optional[Platform] = None,
    topic_id: Optional[int] = None,
    s: Session = Depends(get_session),
):
    return account_mgr.list_accounts(s, platform=platform, by_topic=topic_id)


@app.patch(
    "/accounts/{account_id}", response_model=AccountOut, dependencies=[Depends(require_api_key)]
)
def api_update_account(account_id: int, data: AccountUpdate, s: Session = Depends(get_session)):
    if s.get(Account, account_id) is None:
        raise HTTPException(404, f"account {account_id} not found")
    try:
        return account_mgr.update_account(s, account_id, data)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@app.delete("/accounts/{account_id}", dependencies=[Depends(require_api_key)])
def api_delete_account(account_id: int, s: Session = Depends(get_session)):
    try:
        deleted = account_mgr.delete_account(s, account_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    if not deleted:
        raise HTTPException(404, f"account {account_id} 不存在")
    return {"ok": True, "deleted": account_id}


@app.post("/accounts/import", dependencies=[Depends(require_api_key)])
def api_import_accounts(items: list[AccountIn], s: Session = Depends(get_session)):
    """批量导入账号（从 cookie 文件 / 其它系统迁移过来时用）。"""
    created = []
    failed: list[dict] = []
    for i, item in enumerate(items):
        try:
            created.append(account_mgr.create_account(s, item))
        except Exception as e:
            failed.append({"index": i, "nickname": item.nickname, "error": str(e)})
    return {"created": len(created), "failed": failed, "ids": [a.id for a in created]}


@app.post("/accounts/health-check", dependencies=[Depends(require_api_key)])
async def api_check_account_health(topic_id: int | None = None):
    from ..scheduler.health import check_all_accounts

    return await check_all_accounts(topic_id) if topic_id is not None else await check_all_accounts()


@app.post("/accounts/{account_id}/login", dependencies=[Depends(require_api_key)])
async def api_login_account(account_id: int):
    """触发 publisher.login()，启动扫码流程。

    返回最终是否成功登录；过程中产生的 cookie 由 publisher 写回 credential
    （SSE 推送二维码图见 /accounts/{id}/login/stream，留为 P5+ 增量）。
    """
    import asyncio
    from ..accounts.manager import get_credential
    from ..config import settings
    from ..core.db import session_scope
    from ..core.models import Account
    from ..core.enums import Platform
    from ..publishers.registry import default_registry
    from ..publishers.plugin_sdk import is_publisher_plugin_instance
    from ..runtime.account_lease import AccountOperationLease, AccountOperationLeaseTimeout

    with session_scope() as s:
        a = s.get(Account, account_id)
        if a is None:
            raise HTTPException(404, f"account {account_id} 不存在")
        platform = Platform(a.platform)

    try:
        pubs = default_registry.resolve(platform)
    except Exception:
        raise HTTPException(503, "登录服务暂时不可用，请稍后重试") from None
    if not pubs:
        raise HTTPException(503, "登录服务暂时不可用，请稍后重试")

    try:
        async with AccountOperationLease(
            account_id,
            timeout_seconds=float(settings.account_operation_lock_timeout_seconds),
        ):
            # Load, consume, and replace credential/profile state under the same
            # cross-process account lock used by publish, health, and metrics.
            with session_scope() as s:
                try:
                    cred = get_credential(s, account_id)
                except ValueError:
                    cred = {}
                except Exception:
                    raise HTTPException(503, "登录服务暂时不可用，请稍后重试") from None

            login_publisher = pubs[0]
            if platform == Platform.DOUYIN:
                from ..publishers.browser_video import BrowserVideoPublisher
                from ..publishers.douyin_open_api import DouyinOpenApiPublisher, is_api_credential

                if isinstance(login_publisher, DouyinOpenApiPublisher) and not is_api_credential(cred):
                    login_publisher = next(
                        (pub for pub in pubs if isinstance(pub, BrowserVideoPublisher)),
                        login_publisher,
                    )
            plugin_publisher = is_publisher_plugin_instance(login_publisher)

            try:
                # Keep plugin code in this Task: on Python 3.11, wait_for's
                # child Task can leak SystemExit before this boundary catches it.
                async with asyncio.timeout(300):
                    ok = await login_publisher.login(account_id, cred)
            except TimeoutError:
                raise HTTPException(408, "登录超时（5 分钟内未完成扫码）") from None
            except (Exception, SystemExit) as exc:
                if isinstance(exc, SystemExit) and not plugin_publisher:
                    raise
                raise HTTPException(503, "登录服务暂时不可用，请稍后重试") from None

            # publisher.login 会把凭证写回 cred dict（cookies-based / profile_dir-based
            # 都可能）。持锁直到加密写事务提交，防止并行发布/采集读取半更新状态。
            if ok and cred:
                try:
                    with session_scope() as s:
                        from ..accounts.store import get_store

                        a = s.get(Account, account_id)
                        if a is None:
                            raise HTTPException(404, f"account {account_id} 不存在")
                        a.encrypted_credential = get_store().encrypt(cred)
                except HTTPException:
                    raise
                except Exception:
                    raise HTTPException(503, "登录服务暂时不可用，请稍后重试") from None
    except AccountOperationLeaseTimeout:
        raise HTTPException(409, "账号正在执行其他操作，请稍后重试") from None
    except HTTPException:
        raise
    except OSError:
        raise HTTPException(503, "登录服务暂时不可用，请稍后重试") from None
    except Exception:
        raise HTTPException(503, "登录服务暂时不可用，请稍后重试") from None

    error = None if ok else "登录未成功；请检查账号状态或在可信终端完成登录"
    return {"ok": ok, "account_id": account_id, "error": error}


@app.get("/accounts/{account_id}/dispatch-preview", dependencies=[Depends(require_api_key)])
def api_dispatch_preview(account_id: int, count: int = 1, s: Session = Depends(get_session)):
    """预览分发结果（不实际发布），用于 UI 上验证策略。

    注意：account_id 这里是平台标识占位（不优雅但不破坏路由命名）；
    更稳的是 /platforms/{platform}/dispatch?count=...，留 follow-up。
    """
    from ..accounts.dispatcher import pick_accounts

    a = s.get(Account, account_id)
    if a is None:
        raise HTTPException(404)
    cands = pick_accounts(s, Platform(a.platform), count=count)
    return [
        {
            "account_id": c.account_id,
            "nickname": c.nickname,
            "weight": c.weight,
            "health": c.health,
            "last_publish_at": c.last_publish_at,
        }
        for c in cands
    ]


# ---------------- Jobs ----------------


@app.get("/jobs", response_model=list[JobOut], dependencies=[Depends(require_api_key)])
def api_list_jobs(limit: int = 100, s: Session = Depends(get_session), topic_id: int | None = None, account_id: int | None = None, offset: int = 0):
    query = select(PublishJob).options(
        selectinload(PublishJob.article), selectinload(PublishJob.observations)
    )
    if topic_id is not None:
        query = query.join(Article).join(Account, Account.id == PublishJob.account_id).where(
            (Account.topic_id == topic_id) |
            (Account.topic_id.is_(None) & (Article.topic_id == topic_id))
        )
    if account_id is not None:
        query = query.where(PublishJob.account_id == account_id)
    return [
        _job_out(j)
        for j in s.execute(query.order_by(PublishJob.id.desc()).offset(offset).limit(limit))
        .scalars()
        .all()
    ]


@app.post("/jobs/{job_id}/run", dependencies=[Depends(require_api_key)])
async def api_run_job(job_id: int):
    """同步触发一个 PublishJob（用于调试 / 手动重跑）。"""
    result = await execute_job(job_id)
    return result.model_dump()


@app.post(
    "/jobs/{job_id}/republish",
    response_model=JobOut,
    dependencies=[Depends(require_api_key)],
)
def api_republish_job(
    job_id: int,
    platform_checked: bool = False,
    s: Session = Depends(get_session),
):
    """重发覆盖（publishing-sop §五）：基于失败 job 创建 v2 + 标 v1 superseded。

    - 入参：旧 job_id（必须 status ∈ {FAILED, DEAD}）
    - 行为：建 v2（status=PENDING）+ v1.superseded_by_job_id ← v2.id；**不立刻执行 v2**，
      由 scheduler 按现有节奏拉起，复用风控 / 限流 / dedup 全套兜底。
    - 错误：旧 job 不存在 / 状态不允许重发 → 400
    """
    from ..scheduler.worker import republish_job

    try:
        new_job = republish_job(
            s,
            job_id,
            reason="manual",
            platform_checked=platform_checked,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))

    return _job_out(new_job)


@app.post("/jobs/{job_id}/collect", dependencies=[Depends(require_api_key)])
async def api_collect_metrics(job_id: int):
    """手动触发一次数据采集（不等飞轮调度）。

    Round 6 / TD-Z3-followup-2：传 source="manual" 让 Metrics 行被显式标记，
    24h 触发判定的 source-based 优先级（priority 2）会自动排除这条非飞轮行，
    避免运营手动复采污染健康度评估节点。
    """
    from ..scheduler.metrics import collect_one

    return await collect_one(job_id, source="manual")


@app.get("/topics/heat-rank", dependencies=[Depends(require_api_key)])
def api_heat_rank(limit: int = 10, s: Session = Depends(get_session)):
    """按 heat_score 倒排取热门主题（数据回流飞轮的反馈输入）。"""
    from ..content.heat_engine import top_topics

    return [
        {"id": t.id, "name": t.name, "heat_score": t.heat_score, "keywords": t.keywords}
        for t in top_topics(s, limit=limit)
    ]


@app.get("/health")
def health():
    return {"ok": True}


# ============== Web UI ==============


@app.get("/ui/login", response_class=HTMLResponse)
def ui_login_page(request: Request):
    """UI 登录页。已有有效会话或 dev 模式直接进入控制台。"""
    if api_key_dev_mode(request) or validate_ui_session_cookie(
        request.cookies.get(UI_SESSION_COOKIE)
    ):
        return RedirectResponse("/ui", status_code=303)
    return _templates.TemplateResponse(
        request,
        "login.html",
        {
            "request": request,
            "error": "",
        },
    )


@app.post("/ui/login", response_class=HTMLResponse)
def ui_login(request: Request, api_key: str = Form(default="")):
    """验证 API key 后签发短期 UI session；响应和 cookie 均不回显 key。"""
    if api_key_dev_mode(request):
        return RedirectResponse("/ui", status_code=303)
    if not api_keys_match(api_key):
        return _templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "error": "API key 不正确"},
            status_code=401,
        )
    response = RedirectResponse("/ui", status_code=303)
    set_ui_session_cookie(response, create_ui_session_cookie())
    return response


@app.post("/ui/logout")
def ui_logout(request: Request, csrf_token: str = Form(default="")):
    """注销当前 UI 会话；注销本身也必须通过 CSRF 校验。"""
    verify_ui_csrf(request, csrf_token)
    response = RedirectResponse("/ui/login", status_code=303)
    clear_ui_session_cookie(response)
    return response


@app.get("/ui", response_class=HTMLResponse)
def ui_dashboard(request: Request, s: Session = Depends(get_session)):
    from ..content.heat_engine import top_topics

    from datetime import datetime

    today_start = datetime(datetime.utcnow().year, datetime.utcnow().month, datetime.utcnow().day)
    counts = {
        "topics": s.scalar(select(func.count(Topic.id))) or 0,
        "articles": s.scalar(select(func.count(Article.id))) or 0,
        "accounts": s.scalar(select(func.count(Account.id))) or 0,
        "jobs": s.scalar(select(func.count(PublishJob.id))) or 0,
        "published": s.scalar(
            select(func.count(Article.id)).where(Article.status == ArticleStatus.PUBLISHED)
        )
        or 0,
        "failed": s.scalar(
            select(func.count(PublishJob.id)).where(PublishJob.status == JobStatus.DEAD)
        )
        or 0,
        # 运营看板关键指标
        "pending_review": s.scalar(
            select(func.count(Article.id)).where(Article.status == ArticleStatus.DRAFT)
        )
        or 0,
        "ready": s.scalar(
            select(func.count(Article.id)).where(Article.status == ArticleStatus.READY)
        )
        or 0,
        "today_jobs": s.scalar(
            select(func.count(PublishJob.id)).where(PublishJob.created_at >= today_start)
        )
        or 0,
        "today_success": s.scalar(
            select(func.count(PublishJob.id)).where(
                PublishJob.created_at >= today_start, PublishJob.status == JobStatus.SUCCESS
            )
        )
        or 0,
    }
    # 各平台账号健康（platform → {health: n}）
    health_rows = s.execute(
        select(Account.platform, Account.health, func.count(Account.id)).group_by(
            Account.platform, Account.health
        )
    ).all()
    platform_health: dict = {}
    for plat, health, n in health_rows:
        platform_health.setdefault(plat, {})[health] = n

    recent_jobs = (
        s.execute(select(PublishJob).order_by(PublishJob.created_at.desc()).limit(10))
        .scalars()
        .all()
    )
    return _templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "request": request,
            "counts": counts,
            "platform_health": platform_health,
            "hot_topics": top_topics(s, limit=5),
            "recent_jobs": recent_jobs,
        },
    )


@app.get("/ui/topics", response_class=HTMLResponse)
def ui_topics(request: Request, s: Session = Depends(get_session)):
    rows = [
        {
            "id": t.id,
            "name": t.name,
            "keywords": ", ".join(t.keywords or []),
            "heat_score": round(t.heat_score, 3),
            "created_at": t.created_at,
        }
        for t in s.execute(select(Topic).order_by(Topic.id.desc())).scalars().all()
    ]
    return _templates.TemplateResponse(
        request,
        "list.html",
        {
            "request": request,
            "title": "主题",
            "columns": ["id", "name", "keywords", "heat_score", "created_at"],
            "rows": rows,
            "empty_hint": "POST /topics 创建第一个主题",
        },
    )


@app.get("/ui/articles", response_class=HTMLResponse)
def ui_articles(
    request: Request,
    status: Optional[str] = None,
    content_type: Optional[str] = None,
    s: Session = Depends(get_session),
):
    """素材库统一入口：文章/视频/博客/播客一处管，按状态 + 类型筛选（含「待审」专属视图）。"""
    q = select(Article).order_by(Article.id.desc())
    if status:
        q = q.where(Article.status == status)
    if content_type:
        q = q.where(Article.content_type == content_type)
    rows = [
        {
            "id": a.id,
            "topic_id": a.topic_id,
            "title": a.title,
            "content_type": a.content_type,
            "status": a.status,
            "scheduled_at": a.scheduled_at,
            "created_at": a.created_at,
        }
        for a in s.execute(q).scalars().all()
    ]

    def _chip(label, key, val):
        cur = {"status": status, "content_type": content_type}
        if val is None:
            cur[key] = None
        else:
            cur[key] = val
        qs = "&".join(f"{k}={v}" for k, v in cur.items() if v)
        href = "/ui/articles" + (f"?{qs}" if qs else "")
        active = (status if key == "status" else content_type) == val
        return {"label": label, "href": href, "active": active}

    filters = [
        _chip("全部状态", "status", None),
        _chip("🕒 待审", "status", ArticleStatus.DRAFT.value),
        _chip("✓ 已审", "status", ArticleStatus.READY.value),
        _chip("📤 已分发", "status", ArticleStatus.SCHEDULED.value),
        _chip("✅ 已发布", "status", ArticleStatus.PUBLISHED.value),
        _chip("｜全部类型", "content_type", None),
        _chip("🎬 视频", "content_type", ContentType.VIDEO.value),
        _chip("📝 长文/博客", "content_type", ContentType.LONG_ARTICLE.value),
        _chip("🖼 图文", "content_type", ContentType.IMAGE_TEXT.value),
        _chip("🎙 音频/播客", "content_type", ContentType.AUDIO.value),
    ]
    return _templates.TemplateResponse(
        request,
        "list.html",
        {
            "request": request,
            "title": "素材库",
            "columns": [
                "id",
                "topic_id",
                "title",
                "content_type",
                "status",
                "scheduled_at",
                "created_at",
            ],
            "rows": rows,
            "empty_hint": "POST /articles 创建，或生成/回填后自动入库",
            "link_col": "title",
            "link_id_col": "id",
            "link_prefix": "/ui/articles/",
            "filters": filters,
        },
    )


@app.get("/ui/articles/{article_id}", response_class=HTMLResponse)
def ui_article_detail(
    article_id: int, request: Request, message: str = "", s: Session = Depends(get_session)
):
    """素材详情 + 审核/分发操作页（先审后发）。"""
    art = s.get(Article, article_id)
    if art is None:
        raise HTTPException(404, "素材不存在")
    assets = list(art.assets)
    # 候选账号：素材目标平台下的账号
    plats = [Platform(p) for p in (art.target_platforms or [])]
    candidate_accounts = []
    if plats:
        candidate_accounts = (
            s.execute(select(Account).where(Account.platform.in_([p.value for p in plats])))
            .scalars()
            .all()
        )
    jobs = [
        {
            "id": j.id,
            "account": (
                s.get(Account, j.account_id).nickname
                if s.get(Account, j.account_id)
                else j.account_id
            ),
            "platform": j.platform,
            "status": j.status,
            "platform_url": j.platform_url,
            "finished_at": j.finished_at,
            "created_at": j.created_at,
        }
        for j in s.execute(
            select(PublishJob)
            .where(PublishJob.article_id == article_id)
            .order_by(PublishJob.id.desc())
        )
        .scalars()
        .all()
    ]
    return _templates.TemplateResponse(
        request,
        "article_detail.html",
        {
            "request": request,
            "article": art,
            "assets": assets,
            "candidate_accounts": candidate_accounts,
            "jobs": jobs,
            "message": message,
        },
    )


@app.post("/ui/articles/{article_id}/approve")
def ui_article_approve(
    article_id: int,
    request: Request,
    csrf_token: str = Form(default=""),
    s: Session = Depends(get_session),
):
    """后台按钮：审核通过，回素材详情。"""
    from ..content import distributor

    verify_ui_csrf(request, csrf_token)
    try:
        distributor.approve(s, article_id)
        msg = "已审核通过，可分发"
    except ValueError as e:
        msg = f"操作失败：{e}"
    return RedirectResponse(f"/ui/articles/{article_id}?message={msg}", status_code=303)


@app.post("/ui/articles/{article_id}/distribute")
def ui_article_distribute(
    article_id: int,
    request: Request,
    account_ids: list[int] = Form(default=[]),
    csrf_token: str = Form(default=""),
    s: Session = Depends(get_session),
):
    """后台按钮：分发到所选账号（表单 account_ids 多选；空=按目标平台全选），回素材详情。"""
    from ..content import distributor

    verify_ui_csrf(request, csrf_token)
    try:
        jobs = distributor.distribute(s, article_id, account_ids=account_ids or None)
        from ..scheduler.worker import schedule_job_runs

        scheduled = schedule_job_runs(jobs)
        if scheduled:
            msg = f"已分发到 {len(jobs)} 个账号（已写入持久排期）"
        else:
            msg = f"已分发到 {len(jobs)} 个账号（自动发布未开启，任务保持待执行）"
    except ValueError as e:
        msg = f"分发失败：{e}"
    return RedirectResponse(f"/ui/articles/{article_id}?message={msg}", status_code=303)


@app.get("/ui/accounts", response_class=HTMLResponse)
def ui_accounts(request: Request, s: Session = Depends(get_session)):
    rows = [
        {
            "id": a.id,
            "platform": a.platform,
            "nickname": a.nickname,
            "health": a.health,
            "daily_quota": a.daily_quota,
            "last_publish_at": a.last_publish_at,
            "created_at": a.created_at,
        }
        for a in s.execute(select(Account).order_by(Account.id.desc())).scalars().all()
    ]
    return _templates.TemplateResponse(
        request,
        "list.html",
        {
            "request": request,
            "title": "账号",
            "columns": [
                "id",
                "platform",
                "nickname",
                "health",
                "daily_quota",
                "last_publish_at",
                "created_at",
            ],
            "rows": rows,
            "empty_hint": "POST /accounts 添加账号",
            "link_col": "nickname",
            "link_id_col": "id",
            "link_prefix": "/ui/accounts/",
        },
    )


@app.get("/ui/accounts/{account_id}", response_class=HTMLResponse)
def ui_account_detail(account_id: int, request: Request, s: Session = Depends(get_session)):
    """账号详情：账号信息 + 该号全部发布记录（历史回填 + 系统新发，按账号留痕）。"""
    from ..content import distributor

    acc = s.get(Account, account_id)
    if acc is None:
        raise HTTPException(404, "账号不存在")
    jobs = distributor.list_account_jobs(s, account_id, limit=500)
    rows = []
    backfill_count = 0
    for j in jobs:
        art = s.get(Article, j.article_id)
        is_backfill = bool((art.extra or {}).get("backfill")) if art else False
        if is_backfill:
            backfill_count += 1
        rows.append(
            {
                "id": j.id,
                "article_id": j.article_id,
                "title": art.title if art else "-",
                "content_type": art.content_type if art else "-",
                "status": j.status,
                "backfill": is_backfill,
                "platform_url": j.platform_url,
                "finished_at": j.finished_at,
                "created_at": j.created_at,
            }
        )
    return _templates.TemplateResponse(
        request,
        "account_detail.html",
        {
            "request": request,
            "account": acc,
            "rows": rows,
            "backfill_count": backfill_count,
        },
    )


@app.get("/ui/jobs", response_class=HTMLResponse)
def ui_jobs(request: Request, s: Session = Depends(get_session)):
    rows = [
        {
            "id": j.id,
            "article_id": j.article_id,
            "account_id": j.account_id,
            "platform": j.platform,
            "status": j.status,
            "attempts": f"{j.attempts}/{j.max_attempts}",
            "started_at": j.started_at,
            "platform_url": j.platform_url or "-",
        }
        for j in s.execute(select(PublishJob).order_by(PublishJob.id.desc()).limit(50))
        .scalars()
        .all()
    ]
    return _templates.TemplateResponse(
        request,
        "list.html",
        {
            "request": request,
            "title": "任务",
            "columns": [
                "id",
                "article_id",
                "account_id",
                "platform",
                "status",
                "attempts",
                "started_at",
                "platform_url",
            ],
            "rows": rows,
            "empty_hint": "POST /jobs/{id}/run 触发任务",
        },
    )
