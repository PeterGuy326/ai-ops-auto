from datetime import datetime, timedelta
import json
import re

import httpx
from mcp import Client
from PIL import Image
import pytest
from sqlalchemy import func, select

from ai_ops.agent_contract import creator_publication, mcp_server
from ai_ops.agent_contract.client import AgentContractClient
from ai_ops.agent_contract.creation import CreatorControlPlane
from ai_ops.api.agent_v1 import get_creator_control_plane
from ai_ops.api.main import app
from ai_ops.config import settings
from ai_ops.content import codex_voice
from ai_ops.core.enums import Platform
from ai_ops.core.models import Account, Article, ArticleEditorial, PublishJob, Topic
from ai_ops.publishers.registry import PublisherRegistry
from ai_ops.publishers.wechat_mp_api import WechatMpApiPublisher
from tests.test_creator_connections import ADMIN, open_connection
from tests.test_ui_auth_security import ui_app as ui_app


@pytest.fixture
def workspace(ui_app, tmp_path, monkeypatch):
    web, factory = ui_app
    with factory.begin() as db:
        db.add_all([Topic(name="专栏"), Topic(name="另一个项目")])
        db.flush()
        for topic_id in (1, 2):
            db.add(Account(topic_id=topic_id, nickname=f"公众号 {topic_id}", platform="wechat_mp",
                           health="healthy", created_at=datetime.now() - timedelta(days=90)))
    for name, value in {"wechat_mp_api_publisher_enabled": True, "wechat_mp_api_publish_poll_interval_seconds": 0,
                        "wechat_mp_api_publish_poll_attempts": 1, "data_dir": tmp_path / "data",
                        "agent_asset_import_root": tmp_path / "incoming", "agent_asset_vault_root": tmp_path / "vault"}.items():
        monkeypatch.setattr(settings, name, value)
    credentials = {"appid": "example", "secret": "fixture"}
    monkeypatch.setattr(creator_publication, "get_credential", lambda db, account_id: credentials)
    monkeypatch.setattr("ai_ops.scheduler.worker.get_credential", lambda db, account_id: credentials)
    monkeypatch.setattr("ai_ops.notify.publish_success", lambda job: None)
    monkeypatch.setattr("ai_ops.notify.publish_failed", lambda job: None)
    calls = []
    responses = {
        "stable_token": {"access_token": "fixture"}, "add_material": {"media_id": "cover"},
        "add": {"media_id": "draft"}, "submit": {"publish_id": "delivery"}, "get": {"publish_status": 1},
    }

    def wechat(request):
        calls.append((request.url.path, request.content))
        if request.url.path == "/cgi-bin/draft/get":
            payload = next(json.loads(body) for path, body in calls if path.endswith("/draft/add"))
            return httpx.Response(200, json={"news_item": payload["articles"]})
        return httpx.Response(200, json=responses[request.url.path.rsplit("/", 1)[1]])

    transport = httpx.MockTransport(wechat)
    monkeypatch.setattr(WechatMpApiPublisher, "_client", lambda _self, timeout: httpx.AsyncClient(
        base_url="https://wechat.invalid", transport=transport))
    registry = PublisherRegistry()
    registry.register(Platform.WECHAT_MP, WechatMpApiPublisher, priority=1)
    app.dependency_overrides[get_creator_control_plane] = lambda: CreatorControlPlane(
        session_factory=factory, publisher_registry=registry)

    def forward(request):
        response = web.request(request.method, request.url.path, headers=request.headers, content=request.content)
        return httpx.Response(response.status_code, content=response.content, headers=response.headers)

    monkeypatch.setattr(mcp_server, "AgentContractClient", lambda **kw: AgentContractClient(
        **kw, transport=httpx.MockTransport(forward)))
    return web, factory, calls, responses


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted", [True, False])
async def test_attachment_to_library_and_publication_receipt(workspace, monkeypatch, accepted):
    web, factory, calls, responses = workspace
    grant, _ = open_connection(web, ["read", "create", "publish_wechat"])
    monkeypatch.setenv("AI_OPS_TOKEN", grant["token"])
    monkeypatch.setenv("AI_OPS_MCP_WECHAT_PUBLISH", "1")
    body = "完整原文。\n\n" * 180 + "这是末段。"
    attachment = {"topic_id": 1, "filename": "随手发来的文章.md",
                  "text": "\ufeff---\ntitle: 文章原题\ntags: [local]\n---\n# 文章原题\n\n" + body}
    async with Client(mcp_server.creator_server) as agent:
        async def call(tool, request):
            reply = await agent.call_tool(tool, {"request": request})
            assert not reply.is_error, reply.structured_content
            return reply.structured_content

        staged = await call("import_article_file", attachment)
        assert await call("import_article_file", attachment) == staged
        article_id = staged["content_id"]
        assert (await call("get_draft", {"topic_id": 1, "article_id": article_id}))["body"] == body
        assert not calls
        with factory() as db:
            assert db.scalar(select(func.count(Article.id))) == 1
            assert db.get(ArticleEditorial, article_id).record["source_filename"] == attachment["filename"]
            assert db.scalar(select(func.count(PublishJob.id))) == 0
        accounts = await call("list_publication_accounts", {"topic_id": 1})
        assert [(a["account_id"], a["available"]) for a in accounts["accounts"]] == [(1, True)]
        publish = {"topic_id": 1, "article_id": article_id, "account_id": 1,
                   "expected_content_digest": staged["content_digest"]}
        for wrong in ({**publish, "expected_content_digest": "0" * 64}, {**publish, "account_id": 2}):
            assert (await agent.call_tool("publish_wechat_article", {"request": wrong})).is_error
        assert not calls
        result = await call("publish_wechat_article", publish)
        assert result["visibility"] == "submitted", result
        assert result["public_url"] is None
        with factory() as db:
            assert db.get(Article, article_id).status == "publishing"
        assert await call("publish_wechat_article", publish) == result
        paths = [path for path, _ in calls]
        assert paths == ["/cgi-bin/stable_token", "/cgi-bin/material/add_material", "/cgi-bin/draft/add",
                         "/cgi-bin/freepublish/submit", "/cgi-bin/freepublish/get"]
        article = json.loads(calls[2][1])["articles"][0]
        assert article["title"] == "文章原题" and "这是末段。" in article["content"]
        assert "tags:" not in article["content"]
        url = "https://mp.weixin.qq.com/s/test"
        responses["get"] = ({"publish_status": 0, "article_id": "public-id", "article_detail": {"item": [{"article_url": url}]}}
                            if accepted else {"publish_status": 2})
        saved = await call("get_publication_status", {"topic_id": 1, "job_id": result["job_id"]})
        assert saved["visibility"] == ("public" if accepted else "rejected")
        assert saved["public_url"] == (url if accepted else None)
        with factory() as db:
            assert db.get(Article, article_id).status == ("published" if accepted else "failed")
        assert [p for p, _ in calls].count("/cgi-bin/freepublish/submit") == 1
        assert (await agent.call_tool("get_publication_status", {"request": {"topic_id": 2, "job_id": result["job_id"]}})).is_error


def test_plain_document_and_draft_only_grant(workspace):
    web, _factory, calls, _responses = workspace
    _, auth = open_connection(web, ["read", "create"])
    r = web.post("/v1/creation/drafts/import-file", headers={**auth, "Idempotency-Key": "one-attachment"},
                 json={"topic_id": 1, "filename": "采访.docx", "text": "首段\n\n末段"})
    assert r.status_code == 200, r.text
    article = r.json()
    view = web.get(f"/articles/{article['content_id']}", headers=ADMIN).json()
    assert view["title"] == "采访" and view["body"] == "首段\n\n末段"
    attempt = web.post("/v1/creation/wechat/publish", headers={**auth, "Idempotency-Key": "publish-file-1"},
                       json={"topic_id": 1, "account_id": 1, "article_id": article["content_id"],
                             "expected_content_digest": article["content_digest"]})
    assert attempt.status_code == 403 and not calls


@pytest.mark.asyncio
@pytest.mark.parametrize(("count", "suffix"), [(2, "png"), (5, "jpg")])
async def test_markdown_images_survive_source_removal_and_publish_once(workspace, monkeypatch, tmp_path, count, suffix):
    web, factory, calls, responses = workspace
    grant, _ = open_connection(web, ["read", "create", "publish_wechat"])
    monkeypatch.setenv("AI_OPS_TOKEN", grant["token"])
    monkeypatch.setenv("AI_OPS_MCP_WECHAT_PUBLISH", "1")
    folder = tmp_path / "稿件"
    folder.mkdir()
    lines = ["# 图文验收稿", "第一段。"]
    originals = []
    for i in range(count):
        subdir = folder / str(i)
        subdir.mkdir()
        image = subdir / f"配图.{suffix}"
        Image.new("RGB", (100 + i, 60), (i * 40, 100, 80)).save(image)
        originals.append(image.read_bytes())
        lines.extend([f"![图 {i}]({i}/配图.{suffix})", f"图注 {i}"])
    lines.append("完整末段。")
    file = folder / "长稿.md"
    file.write_text("\n\n".join(lines), encoding="utf-8")
    responses["uploadimg"] = {"url": "https://mmbiz.qpic.cn/mock/uploaded"}
    async with Client(mcp_server.creator_server) as agent:
        async def call(tool, args):
            reply = await agent.call_tool(tool, args)
            assert not reply.is_error, reply.structured_content
            return reply.structured_content

        local = {"topic_id": 1, "path": str(file)}
        draft = await call("import_local_markdown", local)
        assert draft == await call("import_local_markdown", local)
        article_id = draft["content_id"]
        folder.rename(tmp_path / "moved")
        article = web.get(f"/articles/{article_id}", headers=ADMIN).json()
        refs = re.findall(r"!\[图 \d+\]\((/admin/api/articles/\d+/assets/\d+)\)", article["body"])
        assert len(refs) == count
        assert [web.get(ref, headers=ADMIN).content for ref in refs] == originals
        assert article["body"].rstrip().endswith("完整末段。")
        assert not calls
        publish = {"request": {"topic_id": 1, "article_id": article_id, "account_id": 1,
                               "expected_content_digest": draft["content_digest"]}}
        result = await call("publish_wechat_article", publish)
        assert result["visibility"] == "submitted", result
        assert result == await call("publish_wechat_article", publish)
        paths = [path for path, _ in calls]
        assert paths.count("/cgi-bin/media/uploadimg") == count
        assert paths.count("/cgi-bin/material/add_material") == 1
        assert paths.count("/cgi-bin/freepublish/submit") == 1
        payload = next(json.loads(body) for path, body in calls if path.endswith("/draft/add"))
        html = payload["articles"][0]["content"]
        assert "/admin/api/" not in html and html.count(responses["uploadimg"]["url"]) == count
        assert all(f"图注 {i}" in html for i in range(count))
        url = "https://mp.weixin.qq.com/s/image-manuscript"
        responses["get"] = {"publish_status": 0, "article_id": "img-post",
                            "article_detail": {"item": [{"article_url": url}]}}
        receipt = await call("get_publication_status", {"request": {"topic_id": 1, "job_id": result["job_id"]}})
        assert receipt["public_url"] == url
        view = web.get(f"/articles/{article_id}", headers=ADMIN).json()
        assert view["body"] == article["body"] and view["publication_links"][0]["url"] == url
        with factory() as db:
            assert db.scalar(select(func.count(Article.id))) == 1
            assert db.scalar(select(func.count(PublishJob.id))) == 1


def test_local_codex_selected_for_one_project(workspace, monkeypatch):
    web, _factory, _calls, _responses = workspace
    monkeypatch.setattr(codex_voice, "login_status", lambda: {"state": "ready", "message": "已登录"})
    prompts = []

    async def complete(_self, system, user, **options):
        prompts.append(user)
        return '{"title":"素材标题","body":"完整正文"}'
    monkeypatch.setattr(codex_voice.CodexVoiceDriver, "complete", complete)
    assert web.get("/admin/api/local-agents/codex", headers=ADMIN).json()["state"] == "ready"
    path = "/topics/1/writing-settings"
    snapshot = web.get(path, headers=ADMIN).json()
    snapshot["settings"]["writing_agent"] = "codex_cli"
    selected = web.put(path, headers=ADMIN, json=snapshot)
    assert selected.status_code == 200
    assert web.get("/topics/2/writing-settings", headers=ADMIN).json()["settings"]["writing_agent"] is None
    preview = web.post("/topics/1/draft-preview", headers=ADMIN, json={"material": "采访素材"})
    assert preview.json()["body"] == "完整正文" and "采访素材" in prompts[0]
    snapshot = selected.json()
    snapshot["settings"]["writing_agent"] = None
    assert web.put(path, headers=ADMIN, json=snapshot).json()["settings"]["writing_agent"] is None
