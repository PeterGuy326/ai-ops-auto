from datetime import UTC, datetime, timedelta
from io import BytesIO

import httpx

from ai_ops.api import tiktok_inbox
from ai_ops.config import settings
from ai_ops.content.workbench_media import vaulted_media
from ai_ops.core.models import Account, Article, ArticleEditorial, Metrics, PublishJob, Topic
from ai_ops.publishers.tiktok_inbox import TikTokInbox
from ai_ops.scheduler.metrics import ensure_metrics_collection_tasks
from tests import test_ui_auth_security as admin_tests

ui_app = admin_tests.ui_app


def test_dashboard_only_exact_job_window_can_compare_and_zero_is_distinct_from_missing(ui_app):
    client, factory = ui_app
    client.headers["X-API-Key"] = "prod-ui-secret"
    when = datetime.now(UTC).replace(tzinfo=None, microsecond=0) - timedelta(days=8)
    with factory.begin() as db:
        topic = Topic(name="影像")
        db.add(topic)
        db.flush()
        account = Account(platform="wechat_video", topic_id=topic.id, nickname="本人的频道")
        db.add(account)
        db.flush()
        ids = []
        for ix in range(2):
            art = Article(title=f"作品{ix}", content_type="video", topic_id=topic.id)
            db.add(art)
            db.flush()
            job = PublishJob(
                article_id=art.id,
                account_id=account.id,
                platform="wechat_video",
                status="success",
                finished_at=when,
                platform_post_id=f"clip{ix}",
            )
            db.add(job)
            db.flush()
            ensure_metrics_collection_tasks(db, job.id, anchor=when)
            ids.append(job.id)
    for i, job_id in enumerate(ids):
        path = f"/jobs/{job_id}/dashboard-counts"
        sample = {
            "checked_at": (when + timedelta(hours=24)).isoformat() + "Z",
            "post_id": f"clip{i}",
            "evidence": "视频号助手作品页",
            "views": i * 20,
            "likes": 0,
        }
        assert client.post(path, json={**sample, "post_id": "foreign"}).status_code == 409
        first = client.post(path, json=sample)
        assert first.status_code == 200
        assert client.post(path, json=sample).json() == first.json()
        assert client.post(path, json={**sample, "views": 100}).status_code == 409
        evidence = client.get(f"/jobs/{job_id}/evidence").json()
        assert not any(w["counts"] for w in evidence["windows"])
        row = evidence["observed_metrics"][0]
        assert row["likes"] == 0 and row["comments"] is None and row["shares"] is None
    pair = client.get(f"/jobs/{ids[1]}/comparison?seconds=86400").json()
    assert [e["post_id"] for e in pair["entries"]] == ["clip1", "clip0"]
    assert pair["entries"][0]["source"] == "dashboard"
    assert "entries" not in client.get(f"/jobs/{ids[1]}/comparison?seconds=3600").json()
    with factory.begin() as db:
        assert db.query(Metrics).count() == 2


def test_tiktok_operator_delivery_is_project_scoped_and_retries_only_poll_the_receipt(
    ui_app, monkeypatch, tmp_path
):
    client, factory = ui_app
    client.headers["X-API-Key"] = "prod-ui-secret"
    monkeypatch.setattr(settings, "tiktok_inbox_upload_enabled", True)
    monkeypatch.setattr(settings, "agent_asset_vault_root", tmp_path / "vault")
    monkeypatch.setattr(settings, "agent_asset_import_root", tmp_path / "import")
    with factory.begin() as db:
        project, other = Topic(name="本项目"), Topic(name="另一个项目")
        db.add_all([project, other])
        db.flush()
        account = Account(topic_id=project.id, platform="tiktok", nickname="所有者")
        foreign = Account(topic_id=other.id, platform="tiktok", nickname="其他账号")
        art = Article(topic_id=project.id, title="视频", content_type="video")
        db.add_all([account, foreign, art])
        db.flush()
        asset = vaulted_media(
            db,
            art.id,
            BytesIO(b"rendered mp4"),
            ".mp4",
            kind="video",
            source="external_tool",
            meta={"role": "render"},
        )
        db.add(
            ArticleEditorial(
                article_id=art.id,
                record={
                    "media_kind": "video",
                    "rendered_from": 999,
                    "media_assets": [
                        {
                            "role": "render",
                            "edition_asset_id": asset.id,
                            "sha256": asset.content_sha256,
                        }
                    ],
                },
            )
        )
        base = f"/topics/{project.id}/articles/{art.id}/tiktok-inbox"
        wrong = f"/topics/{other.id}/articles/{art.id}/tiktok-inbox"
        approval = {
            "account_id": account.id,
            "sha256": asset.content_sha256,
            "approve_upload": True,
        }
        other_account = foreign.id
    assert client.get(wrong).status_code == 404
    assert client.post(base, json={**approval, "account_id": other_account}).status_code == 404
    assert client.post(base, json={**approval, "sha256": "1" * 64}).status_code == 409
    assert client.post(base, json={**approval, "approve_upload": False}).status_code == 422
    calls = []

    def transport(req):
        calls.append(req.url.path)
        if req.method == "PUT":
            return httpx.Response(201)
        if req.url.path.endswith("user/info/"):
            data = {"user": {"open_id": "operator-id"}}
        elif req.url.path.endswith("/init/"):
            data = {
                "upload_url": "https://open-upload.tiktokapis.com/video/?temporary=hidden",
                "publish_id": "v_inbox~receipt",
            }
        else:
            data = {"status": "SEND_TO_USER_INBOX"}
        return httpx.Response(200, json={"error": {"code": "ok"}, "data": data})

    monkeypatch.setattr(tiktok_inbox, "adapter", TikTokInbox(httpx.MockTransport(transport)))
    monkeypatch.setattr(
        tiktok_inbox,
        "get_credential",
        lambda *a: {"tiktok_open_id": "operator-id", "tiktok_access_token": "secret"},
    )
    first = client.post(base, json=approval)
    assert first.status_code == 200, first.text
    receipt = first.json()
    assert receipt["state"] == "processing" and "temporary" not in first.text
    assert client.post(base, json=approval).json() == receipt
    assert client.post(f"{base}/{receipt['id']}/check").json()["state"] == "inbox"
    assert calls.count("/v2/post/publish/inbox/video/init/") == 1 and calls.count("/video/") == 1
    with factory.begin() as db:
        assert db.query(PublishJob).count() == 0
