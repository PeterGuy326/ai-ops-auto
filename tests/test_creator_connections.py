"""Author a manuscript from the MCP client and review the same draft in the workbench."""

from pathlib import Path
from datetime import datetime

import httpx
from mcp import Client
import pytest
from sqlalchemy import func, select

from ai_ops.agent_contract import mcp_server
from ai_ops.agent_contract.client import AgentContractClient
from ai_ops.agent_contract.creation import CreatorControlPlane
from ai_ops.agent_contract.service import AgentControlPlane
from ai_ops.api.agent_v1 import get_agent_control_plane, get_creator_control_plane
from ai_ops.api.main import app
from ai_ops.config import settings
from ai_ops.core.models import (
    Article,
    CreatorConnection,
    ProjectWritingProfile,
    Topic,
    WritingVoice,
)
from tests.test_ui_auth_security import ui_app as ui_app

ADMIN = {"X-API-Key": "prod-ui-secret"}
VOICE = "a" * 64
OTHER_VOICE = "b" * 64


@pytest.fixture
def project_workspace(ui_app):
    web, factory = ui_app
    app.dependency_overrides[get_agent_control_plane] = lambda: AgentControlPlane(
        session_factory=factory
    )
    app.dependency_overrides[get_creator_control_plane] = lambda: CreatorControlPlane(
        session_factory=factory
    )
    with factory.begin() as db:
        projects = [Topic(name="家常菜"), Topic(name="第二个项目")]
        db.add_all(projects)
        db.flush()
        for topic, version in zip(projects, (VOICE, OTHER_VOICE)):
            db.add_all(
                [
                    Article(
                        topic_id=topic.id,
                        content_type="long_article",
                        title="同名稿件",
                        created_at=datetime(2026, 6, 1, 20),
                        body=f"{topic.name}正文，50 克。",
                    ),
                    WritingVoice(
                        topic_id=topic.id,
                        version=version,
                        name="项目文风",
                        rules=topic.name + "规则",
                        sources=[],
                    ),
                    ProjectWritingProfile(
                        topic_id=topic.id,
                        revision=version,
                        settings={"audience": "厨房新手", "default_voice": version},
                    ),
                ]
            )
    yield web, factory


def open_connection(web, permissions):
    response = web.post(
        "/admin/api/topics/1/agent-connections",
        headers=ADMIN,
        json={"name": "我的 Agent", "permissions": permissions},
    )
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    return result, {"Authorization": f"Bearer {result['token']}"}


@pytest.mark.asyncio
async def test_mcp_to_web_edit_preserves_versions_scope_and_full_manuscript(
    project_workspace, monkeypatch
):
    web, factory = project_workspace
    monkeypatch.setattr(settings, "scheduler_timezone", "Asia/Shanghai")
    connection, headers = open_connection(web, ["read", "create", "revise"])
    assert Path(connection["command"]).is_absolute()
    assert "token" not in web.get("/admin/api/topics/1/agent-connections", headers=ADMIN).json()[0]
    with factory() as db:
        assert db.get(CreatorConnection, connection["id"]).token_sha256 != connection["token"]

    def forward(request):
        response = web.request(
            request.method, request.url.path, headers=request.headers, content=request.content
        )
        return httpx.Response(
            response.status_code, content=response.content, headers=response.headers
        )

    monkeypatch.setenv("AI_OPS_TOKEN", connection["token"])
    monkeypatch.setenv("AI_OPS_URL", "http://127.0.0.1:8000")
    monkeypatch.setattr(
        mcp_server,
        "AgentContractClient",
        lambda **kwargs: AgentContractClient(**kwargs, transport=httpx.MockTransport(forward)),
    )
    async with Client(mcp_server.creator_server) as agent:

        async def call(name, arguments, error=None):
            result = await agent.call_tool(name, arguments)
            assert result.is_error is bool(error), result.structured_content
            if error:
                assert result.structured_content["error"]["code"] == error
            return result.structured_content

        names = {tool.name for tool in (await agent.list_tools()).tools}
        assert names == {
            "list_projects",
            "get_writing_context",
            "list_drafts",
            "get_draft",
            "stage_content",
            "import_article_file",
            "import_local_markdown",
            "propose_revision",
        }
        assert (await call("list_projects", {}))["projects"] == [{"id": 1, "name": "家常菜"}]
        context = await call("get_writing_context", {"request": {"topic_id": 1}})
        assert context["audience"] == "厨房新手" and context["voice_rules"] == "家常菜规则"
        assert [v["version"] for v in context["voices"]] == [VOICE]
        await call(
            "get_writing_context",
            {"request": {"topic_id": 1, "voice_version": OTHER_VOICE}},
            "voice_not_found",
        )
        page = await call("list_drafts", {"request": {"topic_id": 1, "title": "同名稿件"}})
        assert [item["id"] for item in page["drafts"]] == [1]
        day = await call(
            "list_drafts",
            {"request": {"topic_id": 1, "date_from": "2026-06-02", "date_to": "2026-06-02"}},
        )
        assert [item["id"] for item in day["drafts"]] == [1]
        assert day["timezone"] == "Asia/Shanghai"
        await call("get_draft", {"request": {"topic_id": 1, "article_id": 2}}, "draft_not_found")
        await call("list_drafts", {"request": {"topic_id": 2}}, "project_scope_denied")
        full_body = "精确全文。" * 500 + "\r\n\r\n豆腐是 50 克。"
        create = {
            "request": {
                "topic_id": 1,
                "title": "新稿",
                "body": full_body,
                "content_type": "long_article",
            },
            "idempotency_key": "save-complete-001",
        }
        staged = await call("stage_content", create)
        assert await call("stage_content", create) == staged
        article_id = staged["content_id"]
        assert staged["edit_url"] == f"http://127.0.0.1:8000/admin/#/articles/{article_id}"
        await call(
            "stage_content",
            {**create, "request": {**create["request"], "topic_id": 2}},
            "project_scope_denied",
        )
        with factory() as db:
            assert db.scalar(select(func.count()).select_from(Article)) == 3
        page = await call("list_drafts", {"request": {"topic_id": 1, "limit": 1}})
        assert page["next_before_id"] == article_id
        page = await call("list_drafts", {"request": {"topic_id": 1, "before_id": article_id}})
        assert len(page["drafts"]) == 1 and page["next_before_id"] is None
        read = await call("get_draft", {"request": {"topic_id": 1, "article_id": article_id}})
        assert read["body"] == full_body and read["paragraphs"][1]["paragraph"] == 2
        change = {
            "topic_id": 1,
            "article_id": article_id,
            "voice_version": VOICE,
            "base_version": read["draft"]["base_version"],
            "changes": [{"paragraph": 2, "replacement": "豆腐用 50 克。"}],
        }
        await call(
            "propose_revision",
            {
                "request": {
                    **change,
                    "changes": [{"paragraph": 2, "replacement": "豆腐用 25 克。"}],
                },
                "idempotency_key": "alter-fact-01",
            },
            "invalid_revision",
        )
        request = {"request": change, "idempotency_key": "shorten-paragraph-01"}
        proposal = await call("propose_revision", request)
        assert await call("propose_revision", request) == proposal
        assert "+豆腐用 50 克。" in proposal["diff"]
        assert web.get(f"/articles/{article_id}", headers=ADMIN).json()["body"] == full_body
        saved = web.get(f"/articles/{article_id}/editorial", headers=ADMIN).json()
        assert saved["proposal"]["source"]["body"] == full_body
        assert saved["proposal"]["body"] == full_body.replace("豆腐是", "豆腐用")
        # Simulate a subsequent manual save; replaying a new proposal against the old version must fail.
        response = web.patch(
            f"/articles/{article_id}",
            headers=ADMIN,
            json={"title": "人工保存", "body": full_body, "updated_at": saved["updated_at"]},
        )
        assert response.status_code == 200, response.text
        dismissal = web.post(
            f"/articles/{article_id}/editorial/dismiss-proposal",
            headers=ADMIN,
            json={"updated_at": response.json()["updated_at"]},
        )
        assert dismissal.status_code == 200 and dismissal.json()["proposal"] is None
        assert web.get(f"/articles/{article_id}", headers=ADMIN).json()["body"] == full_body
        await call(
            "propose_revision",
            {**request, "idempotency_key": "stale-revision-02"},
            "revision_conflict",
        )
        denied = web.post(
            "/v1/publication-plans",
            headers={**headers, "Idempotency-Key": "not-allowed-01"},
            json={"content_id": article_id, "account_ids": [1]},
        )
        assert denied.status_code == 403
        with factory.begin() as db:
            db.get(Article, article_id).topic_id = 2
        await call("stage_content", create, "draft_not_found")
        await call("propose_revision", request, "draft_not_found")
        assert web.delete(
            f"/admin/api/topics/1/agent-connections/{connection['id']}", headers=ADMIN
        ).json()["revoked"]
        await call("list_projects", {}, "authentication_required")
        await call("stage_content", create, "authentication_required")


def test_create_only_cannot_read_or_store_private_metadata(project_workspace):
    web, _ = project_workspace
    _, headers = open_connection(web, ["create"])
    assert (
        web.post(
            "/v1/creation/drafts/read", headers=headers, json={"topic_id": 1, "article_id": 1}
        ).status_code
        == 403
    )
    response = web.post(
        "/v1/contents",
        headers={**headers, "Idempotency-Key": "no-private-meta"},
        json={
            "topic_id": 1,
            "title": "新稿",
            "body": "正文",
            "content_type": "image_text",
            "extra": {"platform_archive": True},
        },
    )
    assert response.status_code == 422
    assert (
        web.post(
            "/admin/api/topics/1/agent-connections",
            headers=headers,
            json={"name": "新增连接", "permissions": ["read"]},
        ).status_code
        == 401
    )
    assert (
        web.post(
            "/admin/api/topics/1/agent-connections",
            headers=ADMIN,
            json={"name": "无读权限", "permissions": ["revise"]},
        ).status_code
        == 422
    )
