import base64
import hashlib
import json
import plistlib
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from ai_ops.api.main import app
from ai_ops.config import AgentPrincipalConfig, settings
from ai_ops.personal_im.store import Store


def test_share_requires_a_mobile_scope_and_one_explicit_destination(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    share_token = "aop_" + "m" * 40
    admin_token = "aop_" + "a" * 40
    monkeypatch.setattr(settings, "agent_principals", [
        AgentPrincipalConfig(principal_id=identity, type="human", scopes=scopes,
                             token_sha256=hashlib.sha256(token.encode()).hexdigest())
        for identity, scopes, token in (
            ("owner-device", ["im:inbound:ios"], share_token),
            ("owner-admin", ["im:read", "im:send"], admin_token),
        )
    ])
    headers = {"Authorization": f"Bearer {share_token}"}
    client = TestClient(app)
    share_id = str(uuid4())
    preview = base64.b64encode(b"\xff\xd8fixture\xff\xd9").decode()
    payload = {"channel": "ios", "share_id": share_id, "target": "taste", "authorized": True,
               "url": "https://xhslink.com/test", "title": "测试标题",
               "source_app": "小红书", "reason": "结构示例", "cover_jpeg": preview}
    path = "/api/im/inbound"
    assert client.post(path, json=payload).status_code == 401
    assert client.post(path, json={"channel": "legacy"}).status_code == 401
    assert client.post(path, headers={"Authorization": f"Bearer {admin_token}"}, json=payload).status_code == 403
    assert client.post(path, headers=headers, json={**payload, "authorized": False}).status_code == 422
    assert client.post(path, headers=headers, json={**payload, "authorized": 1}).status_code == 422
    assert client.post(path, headers=headers, json={**payload, "url": "file:///secret"}).status_code == 422
    assert client.post(path, headers=headers, json={**payload, "cover_jpeg": "bad"}).status_code == 422
    assert client.get("/api/profile", headers=headers).status_code == 403

    result = client.post(path, headers=headers, json=payload)
    assert result.status_code == 200
    accepted = result.json()
    assert accepted["status"] == "archived" and not accepted["duplicate"]
    result = client.post(path, headers=headers, json=payload)
    assert result.json() == {**accepted, "duplicate": True}
    assert client.post(path, headers=headers, json={**payload, "reason": "diff"}).status_code == 409

    corpus = {"channel": "ios", "share_id": str(uuid4()), "target": "corpus",
              "authorized": True, "text": "这是本人写的一段评论。"}
    assert client.post(path, headers=headers, json=corpus).status_code == 422
    assert client.post(path, headers=headers, json={**corpus, "own_text": True}).status_code == 200

    # Reopen the local SQLite store to verify source provenance and committed content.
    with Store(tmp_path).connect() as db:
        assert db.execute("SELECT COUNT(*) FROM mobile_shares").fetchone()[0] == 2
        content = json.loads(db.execute("SELECT payload FROM mobile_shares WHERE id=?", (accepted["id"],)).fetchone()[0])
        assert content["cover_jpeg"] == preview
        taste = json.loads(db.execute("SELECT details FROM taste_records").fetchone()[0])
        assert taste["platform"] == "xiaohongshu"
        assert taste["action_label"] == "认可形式"
        assert taste["source_id"] == share_id
        assert db.execute("SELECT text FROM im_messages").fetchone()[0] == corpus["text"]


def test_ios_extension_declares_share_inputs_and_shared_keychain_group():
    root = Path(__file__).parents[1] / "ios" / "CreatorShare"
    extension = plistlib.loads((root / "Extension" / "Info.plist").read_bytes())["NSExtension"]
    assert extension["NSExtensionPointIdentifier"] == "com.apple.share-services"
    activation = extension["NSExtensionAttributes"]["NSExtensionActivationRule"]
    assert activation["NSExtensionActivationSupportsWebURLWithMaxCount"] == 1
    assert activation["NSExtensionActivationSupportsText"] is True
    for target in ("App", "Extension"):
        entitlement = plistlib.loads((root / target / "CreatorShare.entitlements").read_bytes())
        assert entitlement["com.apple.security.application-groups"] == ["$(APP_GROUP_ID)"]
        assert "NSPhotoLibraryUsageDescription" not in plistlib.loads((root / target / "Info.plist").read_bytes())
