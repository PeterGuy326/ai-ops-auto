import asyncio
import json

import httpx
import pytest
from sqlalchemy import func, select

from ai_ops.config import settings
from ai_ops.content import douyin_cli_commands as commands
from ai_ops.content.douyin_pack import MediaFile, Pack, Source, _sha256, source_digest
from ai_ops.core import db as core_db
from ai_ops.core.enums import ContentType, Platform, PublisherKind
from ai_ops.core.models import Account, Article, PublishJob, Topic
from ai_ops.publishers.douyin_open_api import DouyinOpenApiPublisher
from ai_ops.publishers import douyin_open_api as api
from ai_ops.publishers.registry import PublisherRegistry
from ai_ops.scheduler import worker
from tests.test_douyin_open_api import CREDENTIAL, ITEM_ID, _content, _err, _ok, _publisher, _Router
from tests.test_ui_auth_security import ui_app as ui_app


def test_status_uses_installed_contract_and_omits_account_metadata(monkeypatch, capsys):
    replies = {
        ("--version",): "douyin-open-cli version 1.0.11",
        ("video", "--help"): "Available Commands:\n  list    List works\n  text    Get text\n\nFlags:\n",
        ("auth", "status"): json.dumps({"ok": True, "data": {"logged_in": True, "open_id": "private"}}),
    }
    monkeypatch.setattr(commands, "_cli", lambda *args: replies[args])
    commands.cli_status()
    assert json.loads(capsys.readouterr().out) == {
        "version": "1.0.11", "video_commands": ["list", "text"],
        "posting_command_listed": False, "logged_in": True,
    }


def test_stage_preserves_source_and_requires_review_with_no_duplicate_drafts(ui_app, monkeypatch, tmp_path):
    client, factory = ui_app
    client.headers["X-API-Key"] = "prod-ui-secret"
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "douyin_open_api_asset_root", tmp_path / "data")
    monkeypatch.setattr(core_db, "SessionLocal", factory)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"small fixture")
    (tmp_path / "carousel").mkdir()
    cards = [tmp_path / "carousel" / f"{index:02d}.png" for index in (1, 2)]
    for index, card in enumerate(cards):
        card.write_bytes(f"card-{index}".encode())
    with factory.begin() as db:
        topic = Topic(name="图文视频测试")
        db.add(topic)
        db.flush()
        account = Account(topic_id=topic.id, platform="douyin", nickname="测试号")
        original = Article(topic_id=topic.id, title="同一篇文章", body="文章内容。", content_type="long_article")
        db.add_all([account, original])
        db.flush()
        account_id, topic_id, original_id = account.id, topic.id, original.id
        source = Source(title=original.title, article_id=original.id, version=original.updated_at.isoformat(),
                        sha256=source_digest(original.title, original.body))
    file = MediaFile(path=video.name, sha256=_sha256(video))
    images = [MediaFile(path=card.relative_to(tmp_path).as_posix(), sha256=_sha256(card)) for card in cards]
    pack = Pack(source=source, topic_id=topic_id, caption="用于送审的短文案",
                carousel=images, video=file, duration_seconds=4, narrated=False)
    first = asyncio.run(commands._stage_pack(pack, tmp_path, account_id, commands.Visibility.PRIVATE))
    second = asyncio.run(commands._stage_pack(pack, tmp_path, account_id, commands.Visibility.PRIVATE))
    assert first == second and first[1] == "draft"
    assert client.post(f"/articles/{first[0]}/distribute", json=[account_id]).status_code == 400
    gallery_args = pack, tmp_path, account_id, commands.Visibility.PRIVATE, commands.MediaFormat.CAROUSEL
    gallery = asyncio.run(commands._stage_pack(*gallery_args))
    assert gallery[0] != first[0] and gallery[1] == "draft"
    assert asyncio.run(commands._stage_pack(*gallery_args)) == gallery
    assert client.post(f"/articles/{gallery[0]}/distribute", json=[account_id]).status_code == 400

    with factory.begin() as db:
        assert db.scalar(select(func.count(PublishJob.id))) == 0
        draft = db.get(Article, first[0])
        content = worker._build_content(draft)
        assert content.douyin_review_sha256 == [file.sha256]
        assert content.extra == {"douyin_private_status": 1, "douyin_cover_tsp": 0.8}
        assert draft.assets[0].meta["source_article"]["article_id"] == original_id
        gallery_draft = db.get(Article, gallery[0])
        assert worker._build_content(gallery_draft).douyin_review_sha256 == [image.sha256 for image in images]
        gallery_draft.assets.reverse()
        assert worker._build_content(gallery_draft).douyin_review_sha256 == []
        db.get(Article, original_id).body = "写手更新了原稿"

    with pytest.raises(ValueError, match="原稿版本已变化"):
        asyncio.run(commands._stage_pack(pack, tmp_path, account_id, commands.Visibility.PRIVATE))


def test_review_video_cannot_fallback_or_send_modified_bytes(tmp_path, monkeypatch):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"before review")
    expected = _sha256(video)
    video.write_bytes(b"changed after review")
    monkeypatch.setattr(settings, "douyin_open_api_asset_root", tmp_path)
    content = _content(str(video), douyin_review_sha256=[expected])
    registry = PublisherRegistry()
    fallback_calls = []

    class Fallback(DouyinOpenApiPublisher):
        kind = PublisherKind.BROWSER_RPA

        async def publish(self, *args):
            fallback_calls.append(args)

    registry.register(Platform.DOUYIN, Fallback)
    unavailable = asyncio.run(worker._try_publishers(Platform.DOUYIN, 1, CREDENTIAL, content, registry=registry))
    assert not unavailable.success and not unavailable.retryable
    assert fallback_calls == []
    router = _Router()
    registry.register(Platform.DOUYIN, lambda: _publisher(router), priority=4)
    blocked = asyncio.run(worker._try_publishers(Platform.DOUYIN, 1, CREDENTIAL, content, registry=registry))
    assert not blocked.success and not blocked.retryable
    assert "已偏离待审预览包" in blocked.error
    assert fallback_calls == [] and router.calls == []


@pytest.mark.parametrize(("receipt", "success", "uncertain"), [
    (_ok(item_id=ITEM_ID), True, False),
    (_err(2114001), False, False),
    (httpx.ReadTimeout("no create receipt"), False, True),
])
def test_carousel_keeps_card_order_and_confirms_only_item_receipt(tmp_path, monkeypatch,
                                                              receipt, success, uncertain):
    cards = [tmp_path / f"{index}.png" for index in (1, 2)]
    for index, card in enumerate(cards):
        card.write_bytes(f"card-{index}".encode())
    monkeypatch.setattr(settings, "douyin_open_api_asset_root", tmp_path)
    staged = _content(
        "", videos=[], content_type=ContentType.IMAGE_TEXT, images=list(map(str, cards)),
        douyin_review_sha256=[_sha256(card) for card in cards], extra={"douyin_private_status": 1},
    )
    media_ids = ["@abcdefghijk", "@lmnopqrstuvwxyz"]

    def upload(request):
        assert b'name="image"' in request.read()
        expected = cards[len(router.calls) - 1].read_bytes()
        assert expected in request.read()
        return _ok(image={"image_id": media_ids[len(router.calls) - 1]})

    router = _Router().on(api._UPLOAD_IMAGE_PATH, upload).on(api._CREATE_IMAGE_TEXT_PATH, receipt)
    result = asyncio.run(_publisher(router).publish(1, CREDENTIAL, staged))
    assert router.paths() == [api._UPLOAD_IMAGE_PATH, api._UPLOAD_IMAGE_PATH, api._CREATE_IMAGE_TEXT_PATH]
    body = json.loads(router.calls[-1].read())
    assert body["image_list"] == media_ids and body["private_status"] == 1
    assert result.success is success and result.outcome_uncertain is uncertain
    assert result.platform_post_id == (ITEM_ID if success else None)

    cards[-1].write_bytes(b"changed later")
    router.calls.clear()
    blocked = asyncio.run(_publisher(router).publish(1, CREDENTIAL, staged))
    assert not blocked.success and not blocked.retryable and not router.calls
