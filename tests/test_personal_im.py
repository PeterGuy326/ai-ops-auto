import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
import typer
from fastapi.testclient import TestClient
from pydantic import SecretStr
from typer.testing import CliRunner

from ai_ops.api.main import app
from ai_ops.cli import app as cli
from ai_ops.config import AgentPrincipalConfig, settings
from ai_ops.personal_im import dingtalk, feishu, router, wecom
from ai_ops.personal_im.base import Receipt, SendRequest, Target
from ai_ops.personal_im.cli_commands import register_im_commands
from ai_ops.personal_im.store import Store


@pytest.mark.parametrize("with_reference", [False, True])
def test_im_registration_extends_one_top_level_group(with_reference):
    root = typer.Typer()
    commands = ["send", "status"]
    if with_reference:
        existing = typer.Typer()
        reference_commands = ["listen-feishu", "capture-pending", "import-text"]

        def fixture_command():
            typer.echo("fixture reference command")

        for name in reference_commands:
            existing.command(name)(fixture_command)
        root.add_typer(existing, name="im")
        commands.extend(reference_commands)
    register_im_commands(root)

    assert [group.name for group in root.registered_groups] == ["im"]
    runner = CliRunner()
    for name in commands:
        result = runner.invoke(root, ["im", name, "--help"])
        assert result.exit_code == 0, result.output
    if with_reference:
        assert runner.invoke(root, ["im", "listen-feishu"]).stdout.strip() == "fixture reference command"


def principal(monkeypatch, *entries):
    monkeypatch.setattr(settings, "agent_principals", [
        AgentPrincipalConfig(principal_id=name, type=kind, scopes=scopes,
                             token_sha256=hashlib.sha256(token.encode()).hexdigest())
        for token, name, kind, scopes in entries
    ])


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "im_targets", [
        Target(channel="feishu", name="fixture", recipient="ou_fixture", kind="user"),
    ])
    return Store(tmp_path)


def test_reservation_commits_before_provider_and_replay_never_sends(local, monkeypatch):
    reached = Event()
    resume = Event()
    backend = router._CHANNELS["feishu"]
    monkeypatch.setattr(backend, "configured", lambda: True)
    request = SendRequest(channel="feishu", to="fixture", text="test", request_id=uuid4())

    def delivery(target, text, request_id):
        assert local.outbound(5)[0]["status"] == "pending"
        reached.set()
        assert resume.wait(5)
        return Receipt("unknown", "provider_timeout")

    monkeypatch.setattr(backend, "send", delivery)
    with ThreadPoolExecutor() as executor:
        original = executor.submit(router.send, request, "owner", local)
        assert reached.wait(5)
        try:
            assert router.send(request, "owner", local)["status"] == "pending"
        finally:
            resume.set()
        assert original.result()["status"] == "unknown"
    assert router.send(request, "owner", local)["status"] == "unknown"
    with pytest.raises(router.SendConflict):
        router.send(request.model_copy(update={"text": "different"}), "owner", local)


def test_send_api_and_cli_keep_failed_corpus(local, monkeypatch):
    owner = "aop_" + "a" * 40
    principal(monkeypatch, (owner, "owner", "human", ["im:send", "im:read"]))
    backend = router._CHANNELS["feishu"]
    monkeypatch.setattr(backend, "configured", lambda: True)
    monkeypatch.setattr(backend, "send", lambda *_: Receipt("failed", "test_rejected"))
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {owner}"}
    payload = {"channel": "feishu", "to": "fixture", "text": "isolated test"}
    assert client.post("/api/im/send", json=payload).status_code == 401
    result = client.post("/api/im/send", json=payload, headers=headers)
    assert result.status_code == 200
    assert result.json()["status"] == "failed"
    log = client.get("/api/im/messages", headers=headers).json()
    assert log["messages"][0]["text"] == payload["text"]
    assert log["messages"][0]["direction"] == "out"

    result = CliRunner().invoke(cli, ["im", "send", "--channel", "feishu", "--to", "fixture",
                                      "--text", "CLI fixture", "--confirm"])
    assert result.exit_code == 1
    assert "test_rejected" in result.stdout
    assert len(local.outbound(5)) == 2


def test_assistant_scope_author_and_replay(local, monkeypatch):
    bridge = "aop_" + "b" * 40
    principal(monkeypatch, (bridge, "archive-bridge", "service", ["im:inbound:feishu"]))
    monkeypatch.setattr(settings, "im_assistant_owners", {"feishu": "ou_owner"})
    headers = {"Authorization": f"Bearer {bridge}"}
    client = TestClient(app)
    payload = {"channel": "feishu", "sender": "ou_owner", "event_id": "om_fixture",
               "text": "收藏 https://mp.weixin.qq.com/s/example"}
    assert client.post("/api/im/inbound", headers=headers, json={**payload, "channel": "wecom"}).status_code == 403
    assert client.post("/api/im/inbound", headers=headers, json={**payload, "sender": "ou_other"}).status_code == 403
    assert client.post("/api/im/send", headers=headers, json={
        "channel": "feishu", "to": "fixture", "text": "test",
    }).status_code == 403
    accepted = client.post("/api/im/inbound", headers=headers, json=payload)
    assert accepted.status_code == 200
    assert accepted.json()["duplicate"] is False
    replay = client.post("/api/im/inbound", headers=headers, json=payload)
    assert replay.json() == {**accepted.json(), "duplicate": True}
    assert client.post("/api/im/inbound", headers=headers, json={**payload, "text": "changed"}).status_code == 409
    with local.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM taste_records").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM im_messages").fetchone()[0] == 1


def test_cli_providers_only_accept_message_receipts(monkeypatch):
    dt_target = Target(channel="dingtalk", name="fixture", recipient="fake-id", kind="group")
    fs_target = Target(channel="feishu", name="fixture", recipient="ou_fixture", kind="user")
    calls = []

    def dt_response(args):
        calls.append(args)
        return 0, {"ok": True, "result": {"openTaskId": "task"}}

    monkeypatch.setattr(dingtalk, "command", dt_response)
    assert dingtalk.DingTalk().send(dt_target, "--danger", "fixture").status == "unknown"
    assert "--content=--danger" in calls[0]
    assert [call[2] for call in calls] == ["+send-to-group", "+messages-query-send-status"]
    assert "--open-task-id=task" in calls[1]

    def verified(args):
        if args[2] == "+messages-query-send-status":
            return 0, {"success": True, "result": {"sendStatus": "SUCCESS", "openMessageId": "new"}}
        return 0, {"success": True, "result": {"openTaskId": "task"}}

    monkeypatch.setattr(dingtalk, "command", verified)
    assert dingtalk.DingTalk().send(dt_target, "text", "fixture").platform_id == "new"
    monkeypatch.setattr(dingtalk, "command", lambda *_: (0, {"ok": True, "result": {"openMessageId": "dt"}}))
    assert dingtalk.DingTalk().send(dt_target, "text", "fixture").platform_id == "dt"
    monkeypatch.setattr(dingtalk, "command", lambda *_: (1, {"error": {"code": "auth_required"}}))
    assert dingtalk.DingTalk().send(dt_target, "text", "fixture").status == "not_authorized"

    def fs_response(args, body, *, timeout):
        assert ["--user-id", "ou_fixture", "--text", "-"] == args[5:9]
        assert body == "literal"
        return 0, {"ok": True, "data": {"message_id": "fs"}}

    monkeypatch.setattr(feishu, "command", fs_response)
    assert feishu.Feishu().send(fs_target, "literal", "fixture").platform_id == "fs"


def test_wecom_requires_platform_message_id(monkeypatch):
    import httpx

    monkeypatch.setattr(settings, "wecom_corp_id", "fixture")
    monkeypatch.setattr(settings, "wecom_secret", SecretStr("fixture-secret"))
    monkeypatch.setattr(settings, "wecom_agent_id", 42)
    original = httpx.Client
    reply = {"errcode": 0, "msgid": "wx"}
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path.endswith("gettoken"):
            return httpx.Response(200, json={"errcode": 0, "access_token": "fixture-token"})
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(wecom.httpx, "Client", lambda **_: original(transport=httpx.MockTransport(handle)))
    recipient = Target(channel="wecom", name="fixture", recipient="user_fixture", kind="user")
    assert wecom.WeCom().send(recipient, "fixture", "id").platform_id == "wx"
    assert len(requests) == 2
    reply["invaliduser"] = "user_fixture"
    assert wecom.WeCom().send(recipient, "fixture", "id").status == "failed"
    reply["errcode"] = 48001
    assert wecom.WeCom().send(recipient, "fixture", "id").status == "not_authorized"
