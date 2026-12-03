"""Exercise an actual SDK client across loopback HTTP, with an isolated authoring database."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import json
import socket

import httpx
import httpx2
from mcp import Client, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
import pytest
import uvicorn
from sqlalchemy import func, select, update

from ai_ops.agent_contract import creation, mcp_server
from ai_ops.agent_contract.client import AgentContractClient
from ai_ops.api.main import app
from ai_ops.api.remote_creator import MCP_PATH, creator_remote_lifespan
from ai_ops.config import Settings, settings
from ai_ops.core.models import AgentOperation, Article, CreatorConnection
from tests.test_creator_connections import ADMIN, open_connection, project_workspace as project_workspace
from tests.test_creator_file_publication import workspace as workspace
from tests.test_ui_auth_security import ui_app as ui_app


@asynccontextmanager
async def loopback_server(monkeypatch):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.setblocking(False)
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        monkeypatch.setattr(settings, "creator_mcp_public_origin", origin)
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_config=None, access_log=False, ws="none"))
        async with creator_remote_lifespan(app):
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if task.done():
                            task.result()
                            raise RuntimeError("loopback server exited before startup")
                        await asyncio.sleep(0.02)
                yield origin
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, 5)


@pytest.mark.asyncio
async def test_creator_stdio_reads_project_over_loopback(project_workspace, monkeypatch, tmp_path):
    web, _ = project_workspace
    async with loopback_server(monkeypatch) as origin:
        grant, _ = open_connection(web, ["read"])
        server = StdioServerParameters(
            command=grant["command"], cwd=tmp_path,
            env={"AI_OPS_MCP_PROFILE": "creator", "AI_OPS_URL": origin,
                 "AI_OPS_TOKEN": grant["token"], "PYTHONUTF8": "1"},
        )
        async with Client(stdio_client(server), read_timeout_seconds=15) as agent:
            assert "list_projects" in {tool.name for tool in (await agent.list_tools()).tools}
            result = await agent.call_tool("list_projects", {})
            assert not result.is_error
            assert result.structured_content["projects"] == [{"id": 1, "name": "家常菜"}]


@pytest.mark.asyncio
async def test_wechat_receipt_refresh_over_stdio_and_http(workspace, monkeypatch, tmp_path):
    web, _factory, calls, responses = workspace
    async with loopback_server(monkeypatch) as origin:
        grant, bearer = open_connection(web, ["read", "create", "publish_wechat", "remote"])
        server = StdioServerParameters(
            command=grant["command"], cwd=tmp_path,
            env={"AI_OPS_MCP_PROFILE": "creator", "AI_OPS_URL": origin, "AI_OPS_TOKEN": grant["token"],
                 "AI_OPS_MCP_WECHAT_PUBLISH": "1"},
        )
        async with (
            Client(stdio_client(server), read_timeout_seconds=15) as local,
            httpx2.AsyncClient(headers=bearer, trust_env=False) as http,
            Client(streamable_http_client(grant["remote_url"], http_client=http)) as remote,
        ):
            for agent in (local, remote):
                tools = {tool.name: tool for tool in (await agent.list_tools()).tools}
                assert ("import_local_markdown" in tools) == (agent is local)
                hints = tools["get_publication_status"].annotations
                assert hints.read_only_hint is False and hints.open_world_hint is True
            accounts = await remote.call_tool("list_publication_accounts", {"request": {"topic_id": 1}})
            assert accounts.structured_content["accounts"][0]["available"]
            article = await local.call_tool("import_article_file", {"request": {
                "topic_id": 1, "filename": "采访.md", "text": "# 作者来稿\n\n首段。\n\n末段。",
            }})
            assert not article.is_error, article.structured_content
            draft = article.structured_content
            publish = {"request": {"topic_id": 1, "account_id": 1, "article_id": draft["content_id"],
                                   "expected_content_digest": draft["content_digest"]}}
            receipt = await remote.call_tool("publish_wechat_article", publish)
            assert receipt.structured_content["visibility"] == "submitted"
            replay = await local.call_tool("publish_wechat_article", publish)
            assert replay.structured_content == receipt.structured_content
            url = "https://mp.weixin.qq.com/s/fixture"
            responses["get"] = {
                "publish_status": 0, "article_id": "fixture", "article_detail": {"item": [{"article_url": url}]},
            }
            lookup = {"request": {"topic_id": 1, "job_id": receipt.structured_content["job_id"]}}
            updated = await local.call_tool("get_publication_status", lookup)
            assert updated.structured_content["public_url"] == url
            cached = await remote.call_tool("get_publication_status", lookup)
            assert cached.structured_content == updated.structured_content
            paths = [path for path, _ in calls]
            assert paths.count("/cgi-bin/freepublish/submit") == 1
            assert paths.count("/cgi-bin/freepublish/get") == 2


class OfflineWriter:
    def __init__(self):
        self.prompts = []

    async def complete(self, system, user, **options):
        payload = json.loads(user)
        self.prompts.append(payload)
        assert payload["项目"]["voice_rules"] == "家常菜规则" and options["text_only"]
        if "写作素材" in payload:
            assert payload["写作素材"] == "准备豆腐 50 克。"
            return json.dumps({"title": "做豆腐", "body": "准备豆腐 50 克。"})
        return json.dumps({"changes": [{"paragraph": 1, "replacement": "备好豆腐 50 克。"}]})


@pytest.mark.asyncio
async def test_real_http_sdk_generation_revision_replay_and_author_adoption(project_workspace, monkeypatch):
    web, factory = project_workspace
    writer = OfflineWriter()
    monkeypatch.setattr(creation, "get_driver", lambda: writer)
    monkeypatch.setenv("AI_OPS_TOKEN", "unrelated-process-token")
    pilot = "/admin/api/topics/1/agent-connections/pilot"
    assert web.get(pilot, headers=ADMIN).json()["connected"] == 0
    async with loopback_server(monkeypatch) as origin:
        grant, bearer = open_connection(web, ["read", "create", "revise", "model", "remote"])
        assert grant["remote_url"] == origin + MCP_PATH
        async with httpx2.AsyncClient(headers=bearer, trust_env=False) as http:
            transport = streamable_http_client(grant["remote_url"], http_client=http)
            async with Client(transport, mode="legacy", read_timeout_seconds=8) as agent:
                assert {t.name for t in (await agent.list_tools()).tools} == {
                    "list_projects", "get_writing_context", "list_drafts", "get_draft", "stage_content",
                    "propose_revision", "generate_draft", "optimize_draft", "import_article_file",
                }
                projects = await agent.call_tool("list_projects", {})
                assert projects.structured_content["projects"] == [{"id": 1, "name": "家常菜"}]
                generate = {"request": {"topic_id": 1, "instructions": "写个食谱", "material": "准备豆腐 50 克。"},
                            "idempotency_key": "generate-recipe"}
                result = await agent.call_tool("generate_draft", generate)
                assert not result.is_error, result.structured_content
                draft = result.structured_content
                assert draft["edit_url"] == f"{origin}/admin/#/articles/{draft['content_id']}"
                assert (await agent.call_tool("generate_draft", generate)).structured_content == draft
                assert len(writer.prompts) == 1
                other = {**generate, "request": {**generate["request"], "topic_id": 2}}
                assert (await agent.call_tool("generate_draft", other)).structured_content["error"]["code"] == "project_scope_denied"

                article_id = draft["content_id"]
                target = {"topic_id": 1, "article_id": article_id}
                read = (await agent.call_tool("get_draft", {"request": target})).structured_content
                optimize = {"request": {**target, "instructions": "缩短句子", "base_version": read["draft"]["base_version"]},
                            "idempotency_key": "optimize-recipe"}
                result = await agent.call_tool("optimize_draft", optimize)
                assert not result.is_error, result.structured_content
                proposal = result.structured_content
                assert (await agent.call_tool("optimize_draft", optimize)).structured_content == proposal
                stale = await agent.call_tool("optimize_draft", {**optimize, "idempotency_key": "optimize-again"})
                assert stale.structured_content["error"]["code"] == "revision_conflict"
                assert len(writer.prompts) == 2
                with factory() as db:
                    assert db.get(Article, article_id).body == "准备豆腐 50 克。"
                before = web.get(pilot, headers=ADMIN).json()
                assert (before["drafts"], before["suggestions"], before["adopted"], before["model_writes"]) == (1, 1, 0, 2)
                approved = web.post(f"/admin/api/articles/{article_id}/editorial/finalize", headers=ADMIN, json={
                    "title": "做豆腐", "body": "备好豆腐 50 克。", "updated_at": proposal["base_version"],
                })
                assert approved.is_success, approved.text
                assert web.get(pilot, headers=ADMIN).json()["adopted"] == 1
                # Simulate a mature cohort using historical timestamps only in the test database.
                first = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=9)
                with factory.begin() as db:
                    db.execute(update(CreatorConnection).where(CreatorConnection.id == grant["id"]).values(first_connected_at=first))
                    db.execute(update(AgentOperation).where(AgentOperation.operation == "generate_draft").values(updated_at=first + timedelta(hours=1)))
                    db.execute(update(AgentOperation).where(AgentOperation.operation == "optimize_draft").values(updated_at=first + timedelta(days=2)))
                cohort = web.get(pilot, headers=ADMIN).json()
                assert (cohort["mature_connections"], cohort["returned_within_week"]) == (1, 1)
                assert web.delete(f"/admin/api/topics/1/agent-connections/{grant['id']}", headers=ADMIN).is_success
                assert (await http.post(grant["remote_url"], json={})).status_code == 401
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Article)) == 3


@pytest.mark.asyncio
async def test_remote_opt_in_origin_and_scoped_discovery(project_workspace, monkeypatch):
    web, _ = project_workspace
    assert web.post(MCP_PATH).status_code == 404
    local, _ = open_connection(web, ["read"])
    async with loopback_server(monkeypatch) as origin:
        scoped, bearer = open_connection(web, ["create", "model", "remote"])
        other = web.post("/admin/api/topics/2/agent-connections", headers=ADMIN,
                         json={"name": "第二个项目的只读连接", "permissions": ["read", "remote"]})
        assert other.status_code == 201
        other_bearer = {"Authorization": "Bearer " + other.json()["token"]}
        async with httpx2.AsyncClient(trust_env=False) as http:
            url = origin + MCP_PATH
            assert (await http.post(url, json={})).status_code == 401
            local_header = {"Authorization": "Bearer " + local["token"]}
            assert (await http.post(url, headers=local_header, json={})).status_code == 403
            for invalid in [{"Origin": "https://foreign.example"}, {"Origin": "null"}, {"Host": "unbound.example"}]:
                assert (await http.post(url, headers=bearer | invalid, json={})).status_code == 403
        async with httpx2.AsyncClient(headers={**bearer, "Origin": origin}, trust_env=False) as http:
            async with Client(streamable_http_client(scoped["remote_url"], http_client=http)) as agent:
                names = {tool.name for tool in (await agent.list_tools()).tools}
                assert "generate_draft" in names and "optimize_draft" not in names
                denied = await agent.call_tool("get_draft", {"request": {"topic_id": 1, "article_id": 1}})
                assert denied.structured_content["error"]["code"] == "insufficient_scope"
                async with httpx2.AsyncClient(headers=other_bearer, trust_env=False) as other_http:
                    async with Client(streamable_http_client(origin + MCP_PATH, http_client=other_http)) as second:
                        assert not {"generate_draft", "optimize_draft"}.intersection(t.name for t in (await second.list_tools()).tools)
                        contexts = await asyncio.gather(
                            agent.call_tool("get_writing_context", {"request": {"topic_id": 1}}),
                            second.call_tool("get_writing_context", {"request": {"topic_id": 2}}),
                        )
                        assert [r.structured_content["project"]["name"] for r in contexts] == ["家常菜", "第二个项目"]
                        crossed = await second.call_tool("get_writing_context", {"request": {"topic_id": 1}})
                        assert crossed.structured_content["error"]["code"] == "project_scope_denied"


@pytest.mark.parametrize("origin", ["http://public.example", "https://host.example/path", "https://user@host.example",
                                     "https://*.example", "https://host.example?q", "https://host.example#frag"])
def test_creator_origin_requires_exact_safe_origin(origin):
    with pytest.raises(ValueError):
        Settings._creator_mcp_origin(origin)


@pytest.mark.asyncio
async def test_delegation_rechecks_revocation_and_owns_one_inference(project_workspace, monkeypatch):
    web, factory = project_workspace
    grant, bearer = open_connection(web, ["create", "model"])
    _, ordinary = open_connection(web, ["create"])
    payload = {"topic_id": 1, "material": "准备豆腐 50 克。", "instructions": "写个食谱"}
    headers = {**bearer, "Idempotency-Key": "hold-for-review"}
    route = "/v1/creation/drafts/generate"
    started = asyncio.Event()
    resume = asyncio.Event()
    calls = []

    class SlowWriter:
        async def complete(self, *_args, **_options):
            calls.append(True)
            started.set()
            await resume.wait()
            return '{"title":"新稿","body":"完成。"}'

    monkeypatch.setattr(creation, "get_driver", SlowWriter)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://127.0.0.1") as http:
        denied = await http.post(route, json=payload, headers={**ordinary, "Idempotency-Key": "read-no-model"})
        assert denied.status_code == 403 and not calls
        work = asyncio.create_task(http.post(route, json=payload, headers=headers))
        try:
            await asyncio.wait_for(started.wait(), 3)
            pending = await http.post(route, json=payload, headers=headers)
            assert pending.status_code == 409 and pending.json()["error"]["code"] == "operation_in_progress"
            collision = await http.post(route, json={**payload, "instructions": "其他要求"}, headers=headers)
            assert collision.status_code == 409 and collision.json()["error"]["code"] == "idempotency_key_reused"
            assert web.delete(f"/admin/api/topics/1/agent-connections/{grant['id']}", headers=ADMIN).is_success
        finally:
            resume.set()
        refused = await asyncio.wait_for(work, 4)
        assert refused.status_code == 401 and refused.json()["error"]["code"] == "grant_revoked"
    with factory() as db:
        assert len(calls) == 1
        assert db.scalar(select(func.count()).select_from(Article)) == 2
        assert db.scalar(select(AgentOperation.response_json)) is None


def test_failed_model_is_redacted_and_same_key_can_recover(project_workspace, monkeypatch):
    web, _ = project_workspace
    _, bearer = open_connection(web, ["create", "model"])
    payload = {"topic_id": 1, "material": "准备豆腐 50 克。", "instructions": "写个食谱"}
    headers = {**bearer, "Idempotency-Key": "retry-after-provider"}
    route = "/v1/creation/drafts/generate"

    class BrokenDriver:
        async def complete(self, *_args, **_options):
            raise RuntimeError("private-provider-response-do-not-echo")

    monkeypatch.setattr(creation, "get_driver", BrokenDriver)
    first = web.post(route, json=payload, headers=headers)
    assert first.status_code == 502 and first.json()["error"]["code"] == "model_failed"
    assert "private-provider-response" not in first.text
    monkeypatch.setattr(creation, "get_driver", OfflineWriter)
    retried = web.post(route, json=payload, headers=headers)
    assert retried.status_code == 200 and retried.json()["state"] == "draft"


@pytest.mark.asyncio
async def test_local_profile_advertises_only_selected_model_tools(project_workspace, monkeypatch):
    web, _ = project_workspace
    grant, _ = open_connection(web, ["create", "model"])
    monkeypatch.setenv(mcp_server.TOKEN_ENV, grant["token"])
    monkeypatch.setenv(mcp_server.URL_ENV, "http://127.0.0.1:8000")
    monkeypatch.setenv(mcp_server.MODEL_TOOLS_ENV, "generate_draft")
    monkeypatch.setattr(creation, "get_driver", OfflineWriter)

    def forward(req):
        response = web.request(req.method, req.url.path, headers=req.headers, content=req.content)
        return httpx.Response(response.status_code, content=response.content, headers=response.headers)

    monkeypatch.setattr(mcp_server, "AgentContractClient", lambda **params: AgentContractClient(
        **params, transport=httpx.MockTransport(forward),
    ))
    async with Client(mcp_server.creator_server) as agent:
        tools = {tool.name for tool in (await agent.list_tools()).tools}
        assert "generate_draft" in tools and "optimize_draft" not in tools
        result = await agent.call_tool("generate_draft", {
            "request": {"topic_id": 1, "material": "准备豆腐 50 克。", "instructions": "写个食谱"},
            "idempotency_key": "stdio-generation",
        })
        assert not result.is_error
        assert result.structured_content["edit_url"].startswith("http://127.0.0.1:8000/admin/#/articles/")
