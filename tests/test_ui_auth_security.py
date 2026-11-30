"""Web UI session、CSRF 与入口日志的安全回归测试。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from ai_ops.api.auth import (
    UI_SESSION_COOKIE,
    UI_SESSION_MAX_AGE_SECONDS,
    create_ui_session_cookie,
    ui_csrf_token,
    validate_ui_session_cookie,
)
from ai_ops.api.main import app, desktop_app, get_session
from ai_ops.config import settings
from ai_ops.core.enums import ArticleStatus
from ai_ops.core.models import Article, Base, PublishJob


@pytest.fixture
def ui_app(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        future=True,
    )

    def _override():
        session = testing_session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    monkeypatch.setattr(settings, "api_key", "prod-ui-secret")
    monkeypatch.setattr(
        "ai_ops.scheduler.worker.schedule_job_runs",
        lambda jobs: None,
    )
    app.dependency_overrides[get_session] = _override
    client = TestClient(app, base_url="https://127.0.0.1")
    try:
        yield client, testing_session
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def _login(client: TestClient, key: str = "prod-ui-secret"):
    return client.post(
        "/ui/login",
        data={"api_key": key},
        follow_redirects=False,
    )


def _csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match is not None, "page should contain a CSRF hidden input"
    return match.group(1)


def test_desktop_forwarded_browser_entry_opens_the_actual_listener():
    with closing(TestClient(desktop_app, base_url="http://127.0.0.1:8000")) as client:
        headers = {"Host": "127.0.0.1:8001"}
        for entry in ("/admin", "/admin/", "/admin/index.html"):
            redirect = client.get(entry + "?view=drafts", headers=headers, follow_redirects=False)
            assert redirect.status_code == 307
            assert redirect.headers["location"] == "http://127.0.0.1:8000/admin/?view=drafts"
            assert "set-cookie" not in redirect.headers
        assert client.post("/admin/session/local", headers=headers).status_code == 403
        assert client.get("/admin/session", headers=headers).status_code == 401


def test_desktop_browser_session_is_scoped_to_admin(ui_app):
    origin = "https://127.0.0.1:8000"
    client = TestClient(desktop_app, base_url=origin, client=("127.0.0.1", 55555))
    with closing(client):
        headers = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
        login = client.post("/admin/session/local", headers=headers)
        assert login.status_code == 200
        assert login.json()["csrf"]
        assert client.get("/admin/session").json() == login.json()
        assert client.get("/admin/api/articles").status_code == 200
        assert client.post("/admin/api/topics", json={}).status_code == 403
        assert client.get("/api/articles").status_code == 401
        client.cookies.clear()
        assert client.get("/admin/api/articles").headers["X-Admin-Session"] == "expired"


@pytest.mark.parametrize(("entry", "peer", "host", "changes"), [
    (app, "127.0.0.1", "127.0.0.1", {}),
    (desktop_app, "192.0.2.10", "127.0.0.1", {}),
    (desktop_app, "127.0.0.1", "192.0.2.10", {}),
    (desktop_app, "127.0.0.1", "127.0.0.1", {"Origin": "https://other.example"}),
    (desktop_app, "127.0.0.1", "127.0.0.1", {"Host": "alias.example", "Origin": "https://alias.example"}),
    (desktop_app, "127.0.0.1", "127.0.0.1", {"Sec-Fetch-Site": "cross-site"}),
    (desktop_app, "127.0.0.1", "127.0.0.1", {"X-Forwarded-For": "127.0.0.1"}),
])
def test_local_session_requires_direct_same_origin_desktop(entry, peer, host, changes, monkeypatch):
    monkeypatch.setattr(settings, "api_key", "desktop-test-key")
    origin = f"https://{host}:8000"
    client = TestClient(entry, base_url=origin, client=(peer, 55555))
    headers = {"Origin": origin, "Sec-Fetch-Site": "same-origin", **changes}
    response = client.post("/admin/session/local", headers=headers)
    assert response.status_code == 403
    assert "set-cookie" not in response.headers
    client.close()


def test_all_ui_pages_require_login_when_api_key_is_configured(ui_app):
    client, _ = ui_app
    for path in ("/ui", "/ui/topics", "/ui/articles", "/ui/accounts", "/ui/jobs"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/ui/login"

    # /api 前缀会被 middleware 改写，不能成为绕过入口。
    response = client.get("/api/ui", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/ui/login"


def test_login_failure_does_not_echo_or_store_submitted_key(ui_app):
    client, _ = ui_app
    submitted = "wrong-key-that-must-not-leak"
    response = _login(client, submitted)
    assert response.status_code == 401
    assert submitted not in response.text
    assert UI_SESSION_COOKIE not in response.cookies
    assert "API key 不正确" in response.text


def test_login_issues_limited_signed_cookie_without_api_key(ui_app):
    client, _ = ui_app
    response = _login(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/ui"

    set_cookie = response.headers["set-cookie"]
    lower = set_cookie.lower()
    assert "httponly" in lower
    assert "secure" in lower
    assert "samesite=strict" in lower
    assert "path=/ui" in lower
    assert f"max-age={UI_SESSION_MAX_AGE_SECONDS}" in lower
    assert settings.api_key not in set_cookie

    token = response.cookies[UI_SESSION_COOKIE]
    session = validate_ui_session_cookie(token)
    assert session is not None

    # 有效 session 可穿过鉴权层；不存在的路由应到达 FastAPI 并返回 404。
    assert client.get("/ui/not-a-route").status_code == 404


def test_session_signature_tamper_and_expiry_are_rejected(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "signing-key-not-in-cookie")
    token = create_ui_session_cookie(now=1_000)
    assert settings.api_key not in token
    assert validate_ui_session_cookie(token, now=1_001) is not None

    parts = token.split(".")
    parts[2] = ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
    tampered = ".".join(parts)
    assert validate_ui_session_cookie(tampered, now=1_001) is None
    assert (
        validate_ui_session_cookie(
            token,
            now=1_000 + UI_SESSION_MAX_AGE_SECONDS + 1,
        )
        is None
    )


def test_logout_requires_bound_csrf_token_and_clears_cookie(ui_app):
    client, _ = ui_app
    response = _login(client)
    session = validate_ui_session_cookie(response.cookies[UI_SESSION_COOKIE])
    assert session is not None

    assert client.post("/ui/logout", follow_redirects=False).status_code == 403
    assert (
        client.post(
            "/ui/logout",
            data={"csrf_token": "wrong"},
            follow_redirects=False,
        ).status_code
        == 403
    )

    response = client.post(
        "/ui/logout",
        data={"csrf_token": ui_csrf_token(session)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/ui/login"
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert client.get("/ui", follow_redirects=False).status_code == 303


def test_approve_and_distribute_require_current_session_csrf(ui_app):
    client, testing_session = ui_app
    api_headers = {"X-API-Key": settings.api_key}
    topic_id = client.post(
        "/topics",
        json={"name": "安全测试", "category": "test"},
        headers=api_headers,
    ).json()["id"]
    account_id = client.post(
        "/accounts",
        json={"platform": "douyin", "nickname": "安全测试号"},
        headers=api_headers,
    ).json()["id"]
    article_id = client.post(
        "/articles",
        json={
            "topic_id": topic_id,
            "title": "CSRF 不得误发",
            "content_type": "video",
            "target_platforms": ["douyin"],
        },
        headers=api_headers,
    ).json()["id"]

    # 未登录的 UI 写操作在进入 handler 前就被拒绝。
    assert (
        client.post(
            f"/ui/articles/{article_id}/approve",
            follow_redirects=False,
        ).status_code
        == 401
    )

    _login(client)
    assert (
        client.post(
            f"/ui/articles/{article_id}/approve",
            follow_redirects=False,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/ui/articles/{article_id}/approve",
            data={"csrf_token": "wrong"},
            follow_redirects=False,
        ).status_code
        == 403
    )
    with testing_session() as session:
        assert session.get(Article, article_id).status == ArticleStatus.DRAFT

    detail = client.get(f"/ui/articles/{article_id}")
    csrf = _csrf_from(detail.text)
    assert (
        client.post(
            f"/ui/articles/{article_id}/approve",
            data={"csrf_token": csrf},
            follow_redirects=False,
        ).status_code
        == 303
    )

    # approve 后 token 仍属于同一会话；缺失 token 的 distribute 不得建 job。
    assert (
        client.post(
            f"/ui/articles/{article_id}/distribute",
            data={"account_ids": account_id},
            follow_redirects=False,
        ).status_code
        == 403
    )
    with testing_session() as session:
        assert session.scalar(select(func.count(PublishJob.id))) == 0

    assert (
        client.post(
            f"/ui/articles/{article_id}/distribute",
            data={"account_ids": account_id, "csrf_token": csrf},
            follow_redirects=False,
        ).status_code
        == 303
    )
    with testing_session() as session:
        assert session.scalar(select(func.count(PublishJob.id))) == 1


def test_csrf_token_cannot_be_reused_by_another_session(ui_app):
    client_a, _ = ui_app
    response_a = _login(client_a)
    session_a = validate_ui_session_cookie(response_a.cookies[UI_SESSION_COOKIE])
    assert session_a is not None

    client_b = TestClient(app, base_url="https://127.0.0.1")
    try:
        _login(client_b)
        response = client_b.post(
            "/ui/logout",
            data={"csrf_token": ui_csrf_token(session_a)},
            follow_redirects=False,
        )
        assert response.status_code == 403
    finally:
        client_b.close()


def test_empty_api_key_keeps_explicit_dev_mode_compatible(ui_app, monkeypatch):
    client, testing_session = ui_app
    monkeypatch.setattr(settings, "api_key", "")
    monkeypatch.setattr(settings, "legacy_dev_auth_bypass", True)
    topic_id = client.post(
        "/topics",
        json={"name": "dev", "category": "test"},
    ).json()["id"]
    article_id = client.post(
        "/articles",
        json={"topic_id": topic_id, "title": "dev 草稿", "content_type": "video"},
    ).json()["id"]

    assert client.get("/ui").status_code == 200
    # dev 模式特意保留无 session、无 CSRF 的本地工作流。
    assert (
        client.post(
            f"/ui/articles/{article_id}/approve",
            follow_redirects=False,
        ).status_code
        == 303
    )
    with testing_session() as session:
        assert session.get(Article, article_id).status == ArticleStatus.READY


def test_agent_principals_disable_empty_key_api_and_ui_bypasses(
    ui_app,
    monkeypatch,
):
    client, _ = ui_app
    monkeypatch.setattr(settings, "api_key", "")
    monkeypatch.setattr(settings, "agent_principals", [object()])

    api_response = client.get("/topics")
    ui_response = client.get("/ui", follow_redirects=False)
    login_response = client.post(
        "/ui/login",
        data={"api_key": ""},
        follow_redirects=False,
    )

    assert api_response.status_code == 401
    assert ui_response.status_code == 303
    assert ui_response.headers["location"] == "/ui/login"
    assert login_response.status_code == 401


def test_entrypoint_never_logs_database_password():
    repo_root = Path(__file__).resolve().parent.parent
    database_url = "postgresql://entry-user:s3cr3t-pass@db.internal:5432/ai_ops"
    env = os.environ.copy()
    env.update({"DATABASE_URL": database_url, "SKIP_MIGRATIONS": "1"})
    result = subprocess.run(
        [shutil.which("bash") or "bash", "./docker-entrypoint.sh", "true"],
        cwd=repo_root,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    output = result.stdout + result.stderr
    assert "DATABASE_URL=<configured>" in output
    assert database_url not in output
    assert "s3cr3t-pass" not in output
    assert "entry-user" not in output


def test_admin_draft_session_media_and_concurrent_edit(ui_app, tmp_path, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile
    from ai_ops.core.models import Asset, Topic

    client, sessions = ui_app
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    media = tmp_path / "outputs" / "cover.jpg"
    media.parent.mkdir()
    media.write_bytes(b"preview")
    with sessions.begin() as session:
        t = Topic(name="选题")
        session.add(t)
        session.flush()
        article = Article(topic_id=t.id, title="原稿", body="正文", content_type="long_article")
        session.add(article)
        session.flush()
        asset = Asset(article_id=article.id, asset_type="image", source="user_upload",
                      local_path=str(media))
        session.add(asset)
        session.flush()
        url = f"/admin/api/articles/{article.id}"
        asset_id = asset.id

    assert client.get(f"{url}/download").status_code == 401
    assert client.get(f"{url}/cover").status_code == 401
    assert client.get(url).status_code == 401
    assert client.post("/admin/session").status_code == 401
    login = client.post("/admin/session", headers={"X-API-Key": settings.api_key})
    assert login.status_code == 200 and "httponly" in login.headers["set-cookie"].lower()
    headers = {"X-CSRF-Token": login.json()["csrf"]}
    assert client.get("/admin/session").json() == login.json()
    assert client.get("/api/articles").status_code == 401
    assert client.get("/admin/api/ui/articles").status_code == 404
    record = client.get(url).json()
    payload = {"title": "改稿", "body": "改后正文", "updated_at": record["updated_at"]}
    assert client.patch(url, json=payload).status_code == 403
    saved = client.patch(url, json=payload, headers=headers)
    assert saved.status_code == 200 and saved.json()["status"] == "draft"
    assert client.patch(url, json=payload, headers=headers).status_code == 409
    assert client.get(url).json()["body"] == "改后正文"
    with ZipFile(BytesIO(client.get(f"{url}/download").content)) as package:
        assert package.namelist() == ["正文.txt", "01.jpg"]
        assert package.read("01.jpg") == b"preview"
        assert package.read("正文.txt").decode("utf-8-sig") == "改稿\n\n改后正文\n"
    assert client.get(f"{url}/assets/{asset_id}").content == b"preview"
    assert client.get(f"{url}/cover").content == b"preview"
    pkg = "2026-11-23-" + "a" * 20 + "-" + "b" * 10
    folder = media.parent / "tech-news" / pkg
    folder.mkdir(parents=True)
    (folder / "cover.jpg").write_bytes(b"source-cover")
    with sessions.begin() as session:
        session.get(Article, record["id"]).extra = {"_tech_news": {"package": pkg}}
    assert client.get(f"{url}/cover").content == b"source-cover"
    art = folder / "editorial-cover.jpg"
    art.write_bytes(b"illustration")
    assert client.get(f"{url}/cover").content == b"illustration"
    with ZipFile(BytesIO(client.get(f"{url}/download").content)) as package:
        assert package.read("封面.jpg") == b"illustration"
    art.unlink()
    art.symlink_to(tmp_path / "private.jpg")
    (folder / "cover.jpg").unlink()
    assert client.get(f"/admin/api/articles/500/assets/{asset_id}").status_code == 404
    with sessions.begin() as session:
        session.get(Article, record["id"]).status = ArticleStatus.READY
        session.get(Asset, asset_id).local_path = str(tmp_path / "private.jpg")
    (tmp_path / "private.jpg").write_bytes(b"private")
    assert client.get(f"{url}/download").status_code == 404
    assert client.get(f"{url}/assets/{asset_id}").status_code == 404
    assert client.get(f"{url}/cover").status_code == 404
    payload["updated_at"] = client.get(url).json()["updated_at"]
    assert client.patch(url, json=payload, headers=headers).status_code == 409


def test_presenter_variant_is_bound_to_the_approved_video_and_local_review(ui_app, tmp_path, monkeypatch):
    import json
    from io import BytesIO
    from zipfile import ZipFile
    from ai_ops.core.models import Asset, Topic
    from ai_ops.news import presenter

    client, sessions = ui_app
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    package = "2026-11-28-" + "a" * 20 + "-" + "b" * 10
    folder = tmp_path / "outputs" / "tech-news" / package
    folder.mkdir(parents=True)
    source = folder / "briefing.mp4"
    source.write_bytes(b"original")
    with sessions.begin() as session:
        topic = Topic(name="测试专题")
        session.add(topic)
        session.flush()
        ids = []
        for title in ("获批的图卡视频", "同目录的其他稿件"):
            article = Article(topic_id=topic.id, title=title, content_type="video",
                              extra={"_tech_news": {"package": package, "edition": "video"}})
            session.add(article)
            session.flush()
            ids.append(article.id)
            session.add(Asset(article_id=article.id, asset_type="video", source="ai_generated",
                              local_path=str(source)))
    manifest = folder / "manifest.json"
    data = {"drafts": {"video": ids[0]}}
    manifest.write_text(json.dumps(data))
    url = f"/admin/api/articles/{ids[0]}"
    assert client.get(url + "/presenter/video").status_code == 401
    login = client.post("/admin/session", headers={"X-API-Key": settings.api_key})
    headers = {"X-CSRF-Token": login.json()["csrf"]}
    assert client.post(url + "/presenter", headers=headers).status_code == 409
    data["approval"] = {"decided_at": "2026-11-28"}
    manifest.write_text(json.dumps(data))
    assert client.get(url + "/presenter/status").json() == {"available": True, "ready": False}
    assert client.get(url + "/presenter/video").status_code == 404
    assert client.post(url + "/presenter").status_code == 403
    monkeypatch.setattr(presenter, "render", lambda p: (p / "presenter.mp4").write_bytes(b"presenter"))
    assert client.post(url + "/presenter", headers=headers).json()["ready"]
    assert client.get(url + "/presenter/video").content == b"presenter"
    assert client.get(f"/admin/api/articles/{ids[1]}/presenter/video").status_code == 404
    with ZipFile(BytesIO(client.get(url + "/download").content)) as archive:
        assert archive.read("01.mp4") == b"original"
        assert archive.read("数字人版.mp4") == b"presenter"
    with sessions() as session:
        assert session.query(PublishJob).count() == 0
