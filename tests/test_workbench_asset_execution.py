from pathlib import Path
import os

import pytest

from ai_ops.agent_contract.service import AgentControlPlane
from ai_ops.api.agent_v1 import get_agent_control_plane
from ai_ops.api.main import app
from ai_ops.config import (
    SCOPE_APPROVAL_DECIDE,
    SCOPE_APPROVAL_READ,
    SCOPE_APPROVAL_REQUEST,
    SCOPE_PLAN_CREATE,
    SCOPE_SCHEDULE_CREATE,
    settings,
)
from ai_ops.core.enums import Platform
from ai_ops.core.models import Account, PublishJob
from ai_ops.publishers.registry import PublisherRegistry
from ai_ops.scheduler.worker import (
    _build_verified_contract_content,
    _try_publishers_with_materialized_assets,
)
from tests.test_agent_contract_api import AGENT_TOKEN, APPROVER_TOKEN, _configured_principal
from tests.test_agent_contract_service import (
    _NamespacedExactPublisher,
    _namespaced_exact_plugin_factory,
)
from tests.test_media_production import make_master, image_bytes
from tests.test_ui_auth_security import ui_app as ui_app


@pytest.mark.asyncio
async def test_workbench_image_review_schedule_and_worker_input(ui_app, tmp_path, monkeypatch):
    client, factory = ui_app
    vault = tmp_path / "vault"
    monkeypatch.setattr(settings, "agent_asset_import_root", tmp_path / "incoming")
    monkeypatch.setattr(settings, "agent_asset_vault_root", vault)
    monkeypatch.setattr(
        settings,
        "agent_principals",
        [
            _configured_principal(
                "writer",
                AGENT_TOKEN,
                principal_type="agent",
                scopes=(SCOPE_PLAN_CREATE, SCOPE_APPROVAL_REQUEST, SCOPE_SCHEDULE_CREATE),
            ),
            _configured_principal(
                "editor",
                APPROVER_TOKEN,
                principal_type="human",
                scopes=(SCOPE_APPROVAL_READ, SCOPE_APPROVAL_DECIDE),
            ),
        ],
    )
    client.headers.update({"X-API-Key": settings.api_key})
    master_id, final = make_master(client, factory)

    async def local_edition(schema, _instruction, payload):
        return schema(zhihu=payload["母稿"])

    monkeypatch.setattr("ai_ops.api.personal_editorial.generate", local_edition)
    editions = client.post(
        f"/articles/{master_id}/editorial/editions",
        json={"updated_at": final["updated_at"], "platforms": ["zhihu"]},
    )
    assert editions.status_code == 200, editions.text
    article_id = editions.json()["editions"][final["final"]]["zhihu"]
    with factory.begin() as db:
        account = Account(
            topic_id=1,
            platform="zhihu",
            nickname="本地审核账号",
            health="healthy",
            profile={"external_account_id": "zhihu:id:local-review"},
            encrypted_credential=b"offline",
        )
        db.add(account)
        db.flush()
        account_id = account.id
    received = []

    class LocalReceiver(_NamespacedExactPublisher):
        async def publish(self, account_id, credential, content):
            target = Path(content.images[0])
            assert content.approved_assets == [] and target.parent.name.startswith(
                ".agent-execution-"
            )
            assert target.read_bytes() == image_bytes()
            if os.name == "nt":
                with pytest.raises(PermissionError):
                    target.open("r+b")
                with pytest.raises(PermissionError):
                    target.unlink()
            received.append(target)
            return await super().publish(account_id, credential, content)

    registry = PublisherRegistry()
    registry.register(
        Platform.ZHIHU,
        _namespaced_exact_plugin_factory(LocalReceiver),
        priority=1,
        registration_id="plugin:tests-ai-ops:tests.zhihu.plugin",
    )
    service = AgentControlPlane(session_factory=factory, publisher_registry=registry)
    app.dependency_overrides[get_agent_control_plane] = lambda: service
    del client.headers["X-API-Key"]
    agent = {"Authorization": f"Bearer {AGENT_TOKEN}"}
    human = {"Authorization": f"Bearer {APPROVER_TOKEN}"}

    def post(url, data, headers, key):
        response = client.post(
            "/v1/" + url, json=data, headers={**headers, "Idempotency-Key": "local-review-" + key}
        )
        assert response.status_code in (200, 201), response.text
        return response.json()

    plan = post(
        "publication-plans",
        {
            "content_id": article_id,
            "account_ids": [account_id],
            "planned_for": "2031-05-06T08:00:00Z",
        },
        agent,
        "plan",
    )
    plan_id = plan["plan_id"]
    request = post("approval-requests", {"plan_id": plan_id}, agent, "request")
    approval_id = request["approval_id"]
    review = client.get(f"/v1/approval-requests/{approval_id}", headers=human).json()
    asset_id = review["content"]["assets"][0]["asset_id"]
    assert (
        client.get(f"/v1/approval-requests/{approval_id}/assets/{asset_id}", headers=human).content
        == image_bytes()
    )
    premature = client.post(
        f"/v1/publication-plans/{plan_id}/schedule",
        json={"plan_id": plan_id},
        headers={**agent, "Idempotency-Key": "schedule-too-early"},
    )
    assert premature.status_code == 409
    post(
        f"approvals/{approval_id}/decision",
        {"expected_plan_digest": review["plan_digest"], "decision": "approved"},
        human,
        "decision",
    )
    result = post(f"publication-plans/{plan_id}/schedule", {"plan_id": plan_id}, agent, "schedule")
    assert (
        post(f"publication-plans/{plan_id}/schedule", {"plan_id": plan_id}, agent, "schedule")
        == result
    )
    with factory() as db:
        job = db.get(PublishJob, result["job_ids"][0])
        content = _build_verified_contract_content(db, job, db.get(Account, account_id))
    delivery = await _try_publishers_with_materialized_assets(
        Platform.ZHIHU,
        account_id,
        {},
        content,
        registry=registry,
        receipt_writer=lambda **_kwargs: None,
    )
    assert delivery.success, delivery.error
    assert len(received) == 1 and not received[0].parent.exists()


@pytest.mark.skipif(os.name != "nt", reason="NTFS directory protection is a Windows property")
def test_windows_vault_rejects_a_preexisting_unprotected_root(tmp_path):
    from io import BytesIO
    from ai_ops.agent_contract.assets import AssetVaultConfigurationError
    from ai_ops.agent_contract.windows_media import store_stream

    existing = tmp_path / "ordinary-folder"
    existing.mkdir()
    with pytest.raises(AssetVaultConfigurationError):
        store_stream(BytesIO(image_bytes()), ".png", vault_root=existing, max_bytes=65536)
    assert list(existing.iterdir()) == []
