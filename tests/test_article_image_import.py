from io import BytesIO

from PIL import Image
import pytest
from sqlalchemy import func, select

from ai_ops.content.article_images import verify_image_bytes
from ai_ops.content.markdown_images import local_image_paths, rewrite_local_images
from ai_ops.core.models import Article, Asset, PublishJob
from tests.test_creator_connections import open_connection
from tests.test_creator_file_publication import workspace as workspace
from tests.test_ui_auth_security import ui_app as ui_app


def test_rewrite_only_rendered_image_destinations():
    body = (
        "    ![indented](skip.png)\n\n"
        "```md\n![fence](skip.png)\n```\n\n"
        r"\![escaped](skip.png) and `![sample](skip.png)` and "
        '![作者](<fig/文 章.png> "图题").\n\n'
        "> ![图][source] plus ![same](fig/%E6%96%87%20%E7%AB%A0.png)\n\n"
        "[普通链接][source]\n\n[source]: other/文%20章.png\n\n"
        "| demo | actual |\n|---|---|\n| `![s](x.png)` | ![s](x.png) |\n"
        "\n![外部图](https://images.example/x.png)\n"
    )
    paths = local_image_paths(body)
    assert paths == ["fig/文 章.png", "other/文 章.png", "x.png"]
    expected = (body.replace('<fig/文 章.png>', "/one")
                .replace("![图][source]", "![图](/two)")
                .replace("fig/%E6%96%87%20%E7%AB%A0.png", "/one")
                .replace("| ![s](x.png) |", "| ![s](/three) |"))
    assert rewrite_local_images(body, dict(zip(paths, ["/one", "/two", "/three"]))) == expected


def test_upload_rejects_truncated_or_non_image_bytes():
    image = BytesIO()
    Image.new("RGB", (3, 3), "red").save(image, "JPEG")
    assert verify_image_bytes(image.getvalue()) == ".jpg"
    for data in (b"<html>not an image</html>", image.getvalue()[:-2]):
        with pytest.raises(ValueError):
            verify_image_bytes(data)


def test_import_with_missing_unexpected_and_unowned_uploads_rolls_back(workspace):
    web, factory, calls, _ = workspace
    _, auth = open_connection(web, ["create", "read"])
    _, other = open_connection(web, ["create", "read"])
    image = BytesIO()
    Image.new("RGB", (3, 4)).save(image, "PNG")
    uploaded = web.post("/v1/creation/projects/1/images", headers=auth, content=image.getvalue())
    assert uploaded.status_code == 200, uploaded.text
    upload_id = uploaded.json()["attachment_id"]
    request = {"topic_id": 1, "filename": "稿件.md",
               "text": "# 标题\n\n![图一](a/图.png)\n\n末段。\n\n![图二](b/图.png)"}
    def send(images, connection=auth):
        return web.post("/v1/creation/drafts/import-file", json={**request, "images": images},
                        headers={**connection, "Idempotency-Key": "complete-manuscript"})
    images = [{"path": path, "attachment_id": upload_id} for path in ("a/图.png", "b/图.png")]
    assert "b/图.png" in send(images[:1]).text
    assert send(images + images[:1]).status_code == 422
    assert send(images, other).status_code >= 400
    assert send([images[0], {**images[1], "attachment_id": upload_id + 999}]).status_code >= 400
    with factory() as db:
        assert db.scalar(select(func.count(Article.id))) == 0
        assert db.scalar(select(func.count(Asset.id)).where(Asset.article_id.is_not(None))) == 0
    imported = send(images)
    assert imported.status_code == 200, imported.text
    assert send(images).json() == imported.json()
    with factory() as db:
        saved = db.get(Article, imported.json()["content_id"])
        assert [a.meta["source_path"] for a in saved.assets] == ["a/图.png", "b/图.png"]
        assert db.scalar(select(func.count(PublishJob.id))) == 0
    assert not calls
