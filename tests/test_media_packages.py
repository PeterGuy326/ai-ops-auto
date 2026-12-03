import io
import json
from zipfile import ZipFile

from sqlalchemy import select

from ai_ops.config import settings
from ai_ops.core.models import Article, ArticleEditorial, Asset, PublishJob, Topic
from tests.test_ui_auth_security import ui_app as ui_app


def test_finalized_master_material_packages_are_replayable_and_project_bound(
    ui_app, tmp_path, monkeypatch
):
    client, factory = ui_app
    client.headers.update({"X-API-Key": settings.api_key})
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "cover.png").write_bytes(b"fixture image")
    with factory.begin() as db:
        db.add_all([Topic(name="食谱"), Topic(name="独立项目")])
        db.flush()
        master = Article(
            topic_id=1,
            title='番茄 "豆腐"',
            body="用豆腐 50 克。\n\n保留全部段落。",
            content_type="long_article",
        )
        db.add(master)
        db.flush()
        db.add(
            Asset(
                article_id=master.id,
                source="user_upload",
                asset_type="image",
                local_path=str(assets / "cover.png"),
            )
        )
        master_id = master.id
        original = {
            "updated_at": master.updated_at.isoformat(),
            "title": master.title,
            "body": master.body,
        }
    paths = f"/topics/1/articles/{master_id}/media-editions"
    fake = {"medium": "video", "revision": "0" * 64}
    assert client.post(paths, json=fake).status_code == 409
    assert client.post(paths.replace("/topics/1/", "/topics/2/"), json=fake).status_code == 404
    final = client.post(f"/articles/{master_id}/editorial/finalize", json=original).json()
    revision = final["final"]
    expected_files = {"video": "分镜与口播.md", "podcast": "播客录制稿.md", "blog": "post.md"}
    for medium, expected in expected_files.items():
        body = {"medium": medium, "revision": revision}
        made = client.post(paths, json=body)
        assert made.status_code == 200, made.text
        assert client.post(paths, json=body).json() == made.json()
        edition_id = made.json()["article_id"]
        state = client.get(f"/articles/{edition_id}/editorial").json()
        assert state["parent"]["id"] == master_id and state["parent"]["revision"] == revision
        response = client.get(f"/articles/{edition_id}/download")
        assert response.status_code == 200, (
            response.text[:150] if response.status_code != 200 else ""
        )
        with ZipFile(io.BytesIO(response.content)) as package:
            manifest = json.loads(package.read("manifest.json"))
            assert manifest["source_revision"] == revision and manifest["project_id"] == 1
            assert (
                manifest["assets"][0]["source_asset_id"]
                != manifest["assets"][0]["edition_asset_id"]
            )
            assert package.read("01.png") == b"fixture image"
            assert "保留全部段落。" in package.read(expected).decode()
            assert original["body"] in package.read("来源定稿.md").decode()
            if medium == "video":
                assert json.loads(package.read("video-brief.json"))["script"] == original["body"]
                assert "(01.png)" in package.read(expected).decode()
            if medium == "podcast":
                assert original["body"] in json.loads(package.read("podcast-brief.json"))["query"]
            if medium == "blog":
                assert package.read(expected).decode().startswith('---\ntitle: "番茄 \\"豆腐\\""')
        with factory() as db:
            article = db.get(Article, edition_id)
            assert article.status == "draft" and article.topic_id == 1
            if medium != "blog":
                assert article.target_platforms == []
    with factory() as db:
        assert len(db.get(ArticleEditorial, master_id).record["media_editions"][revision]) == 3
        assert len(list(db.scalars(select(Article)))) == 4
        assert not list(db.scalars(select(PublishJob)))
