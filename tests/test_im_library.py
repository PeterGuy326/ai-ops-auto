import asyncio
import json
import socket
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ai_ops.agent_contract.creation import CreatorControlPlane
from ai_ops.api.main import app
from ai_ops.api import project_writing, story_angles
from ai_ops.api.agent_v1 import get_creator_control_plane
from ai_ops.config import settings
from ai_ops.core.models import (
    ApprovalRequest, Article, ArticleEditorial, CandidateAnglePlan, PublicationPlan, PublishJob, Topic,
)
from ai_ops.im import feishu, snapshot, store
from ai_ops.news import editorial_line, project_news
from tests.test_ui_auth_security import ui_app as ui_app


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "feishu_app_id", "cli_fixture")
    monkeypatch.setattr(settings, "feishu_allowed_open_ids", ["ou_me"])
    monkeypatch.setattr(settings, "api_key", "test-admin")


def event(text, *, kind="text", sender="ou_me", chat="p2p", identity="user", app_id="cli_fixture",
          message_id="om_sample"):
    message = SimpleNamespace(
        message_id=message_id, message_type=kind, chat_type=chat, content=json.dumps(text)
    )
    author = SimpleNamespace(sender_id=SimpleNamespace(open_id=sender), sender_type=identity)
    header = SimpleNamespace(app_id=app_id, event_type="im.message.receive_v1")
    return SimpleNamespace(header=header, event=SimpleNamespace(message=message, sender=author))


def test_feishu_retry_and_concurrent_delivery():
    share = event(
        {
            "zh_cn": {
                "title": "写作思路",
                "content": [
                    [
                        {"tag": "a", "href": "https://b23.tv/demo", "text": "演讲"},
                        {"tag": "text", "text": "https://mp.weixin.qq.com/s/example。"},
                    ]
                ],
            }
        },
        kind="post",
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(feishu.on_message, [share] * 8))
    entries = store.list_entries("forward", 5, None)
    assert [(e["platform"], e["url"]) for e in entries] == [
        ("公众号", "https://mp.weixin.qq.com/s/example"),
        ("B站", "https://b23.tv/demo"),
    ]
    sent = []

    def send(*args):
        sent.append(args)
        if len(sent) == 1:
            raise TimeoutError

    assert feishu.reply_one(send)
    assert not feishu.reply_one(send)
    with store.database() as db:
        db.execute("UPDATE deliveries SET reply_at=0")
    assert feishu.reply_one(send)
    assert sent[0] == sent[1]
    feishu.on_message(share)
    assert not feishu.reply_one(send)
    repeated = event({"text": "https://b23.tv/demo"}, message_id="om_repeated")
    feishu.on_message(repeated)
    assert [entry["id"] for entry in store.list_entries("forward", 5, None)] == [2, 1]
    assert feishu.reply_one(send) and sent[-1][0] == "om_repeated"
    with store.database() as db:
        assert db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 2


@pytest.mark.parametrize(
    "options", [{"sender": "ou_someone"}, {"chat": "group"}, {"identity": "app"},
                {"kind": "audio"}, {"app_id": "cli_other"}]
)
def test_only_owner_links_from_the_configured_application_are_saved(options):
    feishu.on_message(event({"text": "https://example.test/post"}, **options))
    assert store.list_entries(None, 10, None) == []


def test_plain_private_chat_does_not_collect(monkeypatch):
    feishu.on_message(event({"text": "单聊闲谈"}))
    assert store.list_entries(None, 10, None) == []
    monkeypatch.setattr(settings, "feishu_allowed_open_ids", [])
    feishu.on_message(event({"text": "https://example.test/post"}))
    assert store.list_entries(None, 10, None) == []


def test_api_tags_and_note_delivery():
    client = TestClient(app)
    path = "/api/im/inbound"
    body = {"channel": "local", "message_id": "1", "text": "  记录想法。 "}
    assert client.post(path, json=body).status_code == 401
    assert client.get("/api/references").status_code == 401
    client.headers["X-API-Key"] = "test-admin"
    result = client.post(path, json=body).json()
    assert result == {"action": "note", "duplicate": False, "ids": [1]}
    assert client.post(path, json=body).json()["duplicate"]
    assert client.post(path, json=dict(body, channel="other")).json()["ids"] == [2]
    patch = client.patch("/api/references/1/tags", json={"tags": ["文笔", "文笔"]})
    assert patch.json() == {"tags": ["文笔"]}
    (note,) = client.get("/api/references?action=note&before=2").json()
    assert (note["text"], note["tags"]) == ("记录想法。", ["文笔"])
    assert not feishu.reply_one(lambda *_: pytest.fail("unexpected reply"))


def test_admin_browser_can_use_reference_routes_with_csrf(monkeypatch):
    client = TestClient(app, base_url="https://127.0.0.1", headers={"X-API-Key": "test-admin"})
    login = client.post("/admin/session")
    assert login.status_code == 200, login.text
    client.headers.pop("X-API-Key")
    monkeypatch.setattr(snapshot, "fetch", lambda _: {"title": "浏览器收藏"})
    path = "/admin/api/references"
    body = {"url": "https://example.test/browser-fixture"}
    assert client.get("/admin/api/references").status_code == 200
    assert client.post(path, json=body).status_code == 403
    client.headers["X-CSRF-Token"] = login.json()["csrf"]
    assert client.post(path, json=body).status_code == 200
    assert client.patch("/admin/api/references/1/tags", json={"tags": ["文笔"]}).status_code == 200


def test_capture_after_commit_and_restart(monkeypatch):
    async def read_page(url):
        return (
            url,
            '<meta property="og:title" content="文章"><meta name="author" content="作者">'
            '<img data-src="/cover.jpg"><script>hidden()</script><p>正文</p>',
        )

    monkeypatch.setattr(snapshot, "read_page", read_page)
    entry = store.Inbound(channel="test", message_id="1", text="https://example.com/post")
    store.receive(entry)
    assert store.capture_pending()
    assert not store.capture_pending()
    (row,) = store.list_entries(None, 10, None)
    assert row["status"] == "captured"
    assert row["snapshot"]["cover"] == "https://example.com/cover.jpg"
    assert row["snapshot"]["text"] == "正文"
    assert row["snapshot"]["title"] == "文章"
    assert row["snapshot"]["author"] == "作者"


def test_api_keeps_link_when_page_is_unavailable():
    client = TestClient(app, headers={"X-API-Key": "test-admin"})
    response = client.post(
        "/api/im/inbound",
        json={"channel": "local", "message_id": "2", "text": "https://127.0.0.1/example"},
    )
    assert response.status_code == 200
    (row,) = client.get("/api/references").json()
    assert row["url"] == "https://127.0.0.1/example"
    assert row["status"] == "unavailable"


async def test_validate_each_redirect_and_pin_connection(monkeypatch):
    requests = []

    async def lookup(host, port, **kwargs):
        ip = "8.8.8.8" if host == "public.test" else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    def redirect(req):
        requests.append(req)
        return httpx.Response(302, headers={"Location": "http://private.test/"})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client_type(transport=httpx.MockTransport(redirect), **kw),
    )
    with pytest.raises(snapshot.SnapshotUnavailable, match="公网"):
        await snapshot.read_page("https://public.test/path")
    (req,) = requests
    assert req.url.host == "8.8.8.8"
    assert req.headers["Host"] == req.extensions["sni_hostname"] == "public.test"


def test_official_sdk_dispatch(monkeypatch):
    lark = pytest.importorskip("lark_oapi")
    dispatcher = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(feishu.on_message)
        .build()
    )
    payload = {
        "schema": "2.0",
        "header": {"event_id": "evt", "event_type": "im.message.receive_v1",
                   "app_id": "cli_fixture", "token": ""},
        "event": {
            "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_me"}},
            "message": {
                "message_id": "om_test",
                "chat_type": "p2p",
                "message_type": "text",
                "content": json.dumps({"text": "一条私聊链接 https://example.test/received"}),
            },
        },
    }
    dispatcher._do_without_validation(json.dumps(payload).encode())
    assert store.list_entries("forward", 1, None)[0]["url"] == "https://example.test/received"


async def test_wechat_verification_redirect_is_not_archived(monkeypatch):
    async def lookup(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]

    requests = []

    def verify_redirect(req):
        requests.append(req)
        return httpx.Response(302, headers={"Location": "/mp/wappoc_appmsgcaptcha?anything"})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client_type(transport=httpx.MockTransport(verify_redirect), **kw),
    )
    with pytest.raises(snapshot.SnapshotUnavailable, match="本人验证"):
        await snapshot.read_page("https://mp.weixin.qq.com/s/example")
    assert len(requests) == 1


def test_import_text_keeps_original_link_and_tags(tmp_path):
    from typer.testing import CliRunner
    from ai_ops.im.cli_commands import im_app

    url = "http://127.0.0.1/article"
    store.receive(store.Inbound(channel="test", message_id="1", text=url))
    store.set_tags(1, ["参考"])
    store.capture(1)
    article = tmp_path / "article.txt"
    article.write_text("这是从原文复制的内容。", encoding="utf-8-sig")
    args = ["import-text", "1", str(article), "--title", "标题"]
    assert CliRunner().invoke(im_app, args).exit_code == 0
    (row,) = store.list_entries("forward", 1, None)
    assert (row["status"], row["url"], row["tags"]) == ("captured", url, ["参考"])
    assert row["snapshot"] == {
        "title": "标题",
        "text": "这是从原文复制的内容。",
        "source": "user_supplied",
    }
    assert CliRunner().invoke(im_app, args).exit_code != 0


@pytest.fixture
def owner(ui_app, monkeypatch, tmp_path):
    client, sessions = ui_app
    client.headers["X-API-Key"] = "prod-ui-secret"
    monkeypatch.setattr(project_news.workflow, "root", lambda: tmp_path / "tech-news")
    return client, sessions


@pytest.fixture
def authored_snapshot(monkeypatch):
    async def read_page(url):
        return url, """
            <meta property="og:title" content="作者选中的样文">
            <meta name="author" content="样文作者">
            <meta property="og:image" content="/cover.jpg">
            <nav>导航菜单</nav><article><h2>第一节</h2><p>为什么写样文？</p>
            <img src="/inline.jpg"><p>这句全文不应出现在模型里。</p></article>
        """

    monkeypatch.setattr(snapshot, "read_page", read_page)
    inbox_url = "https://example.test/liked"
    return inbox_url


def test_collection_has_no_editorial_or_publication_side_effects(owner, authored_snapshot, monkeypatch):
    client, sessions = owner
    topic = client.post("/topics", json={"name": "隔离项目"}).json()["id"]
    root = project_news.workflow.root()
    before = set(root.rglob("*")) if root.exists() else set()

    async def unexpected_model(*args, **kwargs):
        pytest.fail("collection called the writer model")

    monkeypatch.setattr(project_writing, "generate", unexpected_model)
    monkeypatch.setattr(story_angles, "generate", unexpected_model)
    feishu.on_message(event({"text": authored_snapshot}))
    sent = []
    assert feishu.process_pending(lambda *args: sent.append(args))
    assert not feishu.process_pending(lambda *_: pytest.fail("duplicate reply"))
    assert sent[0][1] == "已入参考库。"
    items = client.get("/api/references").json()
    assert items[0]["snapshot"]["structure"]["image_positions"] == [1]
    assert items[0]["snapshot"]["cover"].endswith("/cover.jpg")
    assert "导航菜单" not in items[0]["snapshot"]["text"]
    assert project_news.workflow.root() == root
    assert set(root.rglob("*")) == before
    with sessions() as db:
        assert db.get(Topic, topic)
        for model in (Article, CandidateAnglePlan, PublicationPlan, ApprovalRequest, PublishJob):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_historical_database_rows_remain_visible_without_replaying_reviews(tmp_path):
    import sqlite3

    root = tmp_path / "im"
    root.mkdir()
    with sqlite3.connect(root / "library.sqlite3") as db:
        db.executescript("""
            CREATE TABLE deliveries (
                id INTEGER PRIMARY KEY, channel TEXT NOT NULL, message_id TEXT NOT NULL, text TEXT NOT NULL,
                received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reply_at INTEGER,
                reply_attempts INTEGER NOT NULL DEFAULT 0,
                UNIQUE(channel,message_id)
            );
            CREATE TABLE entries (
                id INTEGER PRIMARY KEY, delivery_id INTEGER NOT NULL REFERENCES deliveries(id), action TEXT NOT NULL,
                url TEXT, platform TEXT, status TEXT NOT NULL, snapshot TEXT, tags TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE reference_reviews (
                entry_id INTEGER PRIMARY KEY REFERENCES entries(id), topic_id INTEGER NOT NULL, handed_off_at TEXT
            );
            INSERT INTO deliveries VALUES (9,'feishu','om_old','旧收藏','2026-12-02 07:00:00',NULL,0);
            INSERT INTO entries VALUES (18,9,'forward','https://example.test/old','网页','captured',
                '{"title":"旧标题","text":"旧正文","images":[]}', '["文笔","旧标签"]');
            INSERT INTO reference_reviews VALUES (18,99,NULL);
        """)
    client = TestClient(app, headers={"X-API-Key": "test-admin"})
    (historical,) = client.get("/api/references?tag=文笔").json()
    assert historical["id"] == 18 and historical["snapshot"]["text"] == "旧正文"
    assert historical["tags"] == ["文笔", "旧标签"]
    assert not feishu.process_pending(lambda *_: pytest.fail("unexpected reply"))
    with store.database() as db:
        assert tuple(db.execute("SELECT * FROM reference_reviews").fetchone()) == (18, 99, None)
    path = "/api/im/inbound"
    result = client.post(path, json={"channel": "feishu", "message_id": "om_old", "text": "旧收藏"})
    assert result.json() == {"ids": [18], "action": "forward", "duplicate": True}


def test_explicit_material_reference_is_scoped_pinned_and_compared(owner, authored_snapshot, monkeypatch):
    client, sessions = owner
    home = client.post("/topics", json={"name": "自己的专题"}).json()["id"]
    other = client.post("/topics", json={"name": "其他专题"}).json()["id"]
    for name, url in (("selected", authored_snapshot), ("unused", "https://example.test/not-chosen")):
        client.post("/im/inbound", json={"channel": "fixture", "message_id": name, "text": url}).raise_for_status()
    client.patch("/references/1/tags", json={"tags": ["文笔", "排版"]}).raise_for_status()
    assert [row["id"] for row in client.get("/references?tag=排版").json()] == [1]
    payloads = []

    async def generate(schema, instruction, payload):
        payloads.append(payload)
        return schema(title="自己的稿", body="## 小节\n\n我们怎样开始？\n\n![图](local.jpg)\n\n下一段。")

    monkeypatch.setattr(project_writing, "generate", generate)
    preview = f"/topics/{home}/draft-preview"
    plain = client.post(preview, json={"material": "自有材料"}).json()
    assert "reference_receipt" not in plain and "作者指定的参考格式" not in payloads[-1]
    selected = client.post(preview, json={"material": "自有材料", "reference_ids": [1]}).json()
    selected_input, = payloads[-1]["作者指定的参考格式"]
    assert selected_input["参考编号"] == 1 and selected_input["段落字数"] == [7, 13]
    assert selected_input["配图所在段落"] == [1] and selected_input["开头方式"] == "提问"
    assert "这句全文" not in str(payloads[-1]) and authored_snapshot not in str(payloads[-1])

    create = f"/topics/{home}/reference-drafts"
    assert client.post(f"/topics/{other}/reference-drafts", json={**selected, "reference_ids": [1]}).status_code == 409
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Article)) == 0
    client.patch("/references/1/tags", json={"tags": ["文笔"]}).raise_for_status()
    assert client.post(create, json={**selected, "reference_ids": [1]}).status_code == 409
    selected = client.post(preview, json={"material": "自有材料", "reference_ids": [1]}).json()
    saved = client.post(create, json={**selected, "reference_ids": [1]})
    assert saved.status_code == 201, saved.text
    article_id = saved.json()["id"]
    path = f"/topics/{home}/articles/{article_id}/references"
    foreign = f"/topics/{other}/articles/{article_id}/references"
    article = client.get(f"/articles/{article_id}").json()
    assert article["status"] == "draft" and not article["target_platforms"]
    assert client.get(foreign).status_code == 404
    monkeypatch.setitem(app.dependency_overrides, get_creator_control_plane,
                        lambda: CreatorControlPlane(session_factory=sessions))
    grant = client.post(f"/admin/api/topics/{home}/agent-connections",
                        json={"name": "单项目创作连接", "permissions": ["read"]})
    assert grant.status_code == 201
    with closing(TestClient(app)) as agent:
        auth = {"Authorization": "Bearer " + grant.json()["token"]}
        assert agent.post("/v1/creation/projects", json={}, headers=auth).status_code == 200
        assert agent.get("/references", headers=auth).status_code == 401
        assert agent.get(path, headers=auth).status_code == 401
    edit = {"updated_at": article["updated_at"], "reference_ids": [2]}
    assert client.put(foreign, json=edit).status_code == 404
    response = client.put(path, json=edit)
    assert response.status_code == 200, response.text
    version, = response.json()["versions"]
    assert version["structure"]["image_positions"] == [1]
    assert version["inputs"][0]["url"] == authored_snapshot and version["inputs"][0]["author"] == "样文作者"
    assert version["selected"][0]["id"] == 2
    assert client.put(path, json=edit).status_code == 409

    client.delete("/references/1").raise_for_status()
    assert [row["id"] for row in client.get("/references").json()] == [2]
    article = client.get(f"/articles/{article_id}").json()
    client.patch(f"/articles/{article_id}", json={
        "updated_at": article["updated_at"], "title": "修订稿", "body": "另一版的正文。",
    }).raise_for_status()
    data = client.get(path).json()
    assert data["current"]["version"] != version["version"]
    assert data["versions"] == [version]
    with sessions() as db:
        for model in (PublicationPlan, ApprovalRequest, PublishJob):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_author_can_select_capture_when_drafting_an_existing_approved_topic(owner, authored_snapshot, monkeypatch):
    client, sessions = owner
    first = client.post("/topics", json={"name": "已批准选题的项目"}).json()["id"]
    other = client.post("/topics", json={"name": "不同项目"}).json()["id"]
    item = project_news.add_manual(first, "独立选题", "经本人批准", "https://example.test/evidence")
    project_news.decide(first, item["id"], "approved")
    feishu.on_message(event({"text": authored_snapshot}))
    assert store.capture_pending()

    async def generate(schema, instruction, payload):
        if schema is story_angles.Pitches:
            assert "作者指定的参考格式" not in payload
            return schema(options=[
                {"question": "读者为什么关心？", "opening": "选中的开头。", "article_ids": [], "missing": []},
                {"question": "哪里能查证？", "opening": "查看证据。", "article_ids": [], "missing": []},
            ])
        chosen, = payload["作者指定的参考格式"]
        assert chosen["参考编号"] == 1 and chosen["开头方式"] == "提问"
        assert payload["内容路线"] == editorial_line.read_line() and payload["文风"]
        assert "这句全文" not in str(payload) and authored_snapshot not in str(payload)
        return schema(title="按选题出稿", body="独立的正文。")

    monkeypatch.setattr(story_angles, "generate", generate)
    path = f"/news/candidates/{item['id']}/angles"
    revision = client.post(path, params={"topic_id": first}).json()["revision"]
    choice = {"index": 0, "question": "明确的读者问题？", "opening": "负责人输入。",
              "revision": revision, "reference_ids": [1]}
    assert client.post(path + "/draft", params={"topic_id": other}, json=choice).status_code == 404
    def failed_association(*args):
        raise IntegrityError("isolated association write", {}, RuntimeError("isolated failure"))

    with monkeypatch.context() as failure:
        failure.setattr(story_angles.references, "with_association", failed_association)
        assert client.post(path + "/draft", params={"topic_id": first}, json=choice).status_code == 409
    with sessions() as db:
        assert db.get(CandidateAnglePlan, (first, item["id"])).article_id is None
        assert db.scalar(select(func.count()).select_from(Article)) == 0
        assert db.scalar(select(func.count()).select_from(ArticleEditorial)) == 0

    result = client.post(path + "/draft", params={"topic_id": first}, json=choice)
    assert result.status_code == 200, result.text
    article_id = result.json()["article_id"]
    linked = client.get(f"/topics/{first}/articles/{article_id}/references").json()
    version, = linked["versions"]
    assert version["version"] == linked["current"]["version"]
    assert version["inputs"][0]["message_id"] == "om_sample"
    assert "reference_versions" not in client.get(f"/articles/{article_id}").json()["extra"]
    assert client.post(path + "/draft", params={"topic_id": first}, json=choice).json()["article_id"] == article_id
    assert client.post(path + "/draft", params={"topic_id": first}, json={**choice, "reference_ids": []}).status_code == 409
    quick = client.post(f"/news/candidates/{item['id']}/quick-draft", params={"topic_id": first})
    assert quick.json()["article_id"] == article_id
    assert client.post(f"/articles/{article_id}/approve").status_code == 400
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Article)) == 1
        assert db.scalar(select(func.count()).select_from(ArticleEditorial)) == 1
        assert db.scalar(select(func.count()).select_from(PublishJob)) == 0
