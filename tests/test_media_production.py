import io
import json
from pathlib import Path
import struct
import subprocess
import wave
from zipfile import ZipFile

from PIL import Image
import pytest
from sqlalchemy import func, select

from ai_ops.config import settings
from ai_ops.core.models import Article, Asset, PublishJob, Topic
from ai_ops.news import media
from ai_ops.news.presenter import ffmpeg_binary
from tests.test_ui_auth_security import ui_app as ui_app


@pytest.mark.parametrize("bold_installed", [False, True], ids=["missing-bold", "unreadable-bold"])
def test_title_font_falls_back_to_regular(monkeypatch, bold_installed):
    monkeypatch.delenv("TECH_NEWS_FONT", raising=False)
    available = {"NotoSansCJK-Regular.ttc"}
    if bold_installed:
        available.add("NotoSansCJK-Bold.ttc")
    monkeypatch.setattr(Path, "is_file", lambda path: path.name in available)
    regular = media.ImageFont.load_default()

    def load_font(filename, size):
        if Path(filename).name == "NotoSansCJK-Regular.ttc" and size == 46:
            return regular
        raise OSError("font unavailable")

    monkeypatch.setattr(media.ImageFont, "truetype", load_font)
    assert media.font(46, bold=True) is regular


def image_bytes():
    data = io.BytesIO()
    Image.new("RGB", (16, 16), "orange").save(data, format="PNG")
    return data.getvalue()


def wav_bytes():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as pcm:
        pcm.setparams((1, 2, 16000, 0, "NONE", ""))
        pcm.writeframes(struct.pack("<hh", 350, -350) * 4000)
    return buffer.getvalue()


def make_master(client, factory):
    with factory.begin() as db:
        db.add_all([Topic(name="媒体制作"), Topic(name="独立项目")])
        db.flush()
        master = Article(
            topic_id=1, title="本地试播", body="这是试播版。", content_type="long_article"
        )
        db.add(master)
        db.flush()
        article_id = master.id
        original = {
            "updated_at": master.updated_at.isoformat(),
            "title": master.title,
            "body": master.body,
        }
    base = f"/articles/{article_id}/editorial"
    image = client.post(
        base + "/source-images",
        files={"file": ("配图.png", image_bytes())},
        data={"updated_at": original["updated_at"]},
    )
    assert image.status_code == 200, image.text
    original["updated_at"] = image.json()["updated_at"]
    final = client.post(base + "/finalize", json=original)
    assert final.status_code == 200, final.text
    return article_id, final.json()


@pytest.mark.parametrize("medium", ["video", "podcast"])
def test_upload_render_download_and_replay(ui_app, tmp_path, monkeypatch, medium):
    try:
        ffmpeg = ffmpeg_binary()
    except ValueError:
        pytest.skip("FFmpeg is needed to encode and decode this production")
    client, factory = ui_app
    client.headers.update({"X-API-Key": settings.api_key})
    monkeypatch.setattr(settings, "agent_asset_vault_root", tmp_path / "vault")
    monkeypatch.setattr(settings, "agent_asset_import_root", tmp_path / "in")
    master_id, finalized = make_master(client, factory)
    edition = client.post(
        f"/topics/1/articles/{master_id}/media-editions",
        json={"revision": finalized["final"], "medium": medium},
    )
    assert edition.status_code == 200, edition.text
    edition_id = edition.json()["article_id"]
    path = f"/topics/1/articles/{edition_id}"
    state = client.get(f"/articles/{edition_id}/editorial").json()

    def upload(role, name, data, stamp):
        return client.post(
            path + "/media-inputs",
            data={"role": role, "updated_at": stamp},
            files={"file": (name, data)},
        )

    wave_data = wav_bytes()
    first_stamp = state["updated_at"]
    assert upload("voiceover", "recording.wav", b"bad audio", first_stamp).status_code == 422
    narration = upload("voiceover", "recording.wav", wave_data, first_stamp)
    assert narration.status_code == 200, narration.text
    assert upload("voiceover", "retry.wav", wave_data, first_stamp).json() == narration.json()
    assert upload("music", "music.wav", wave_data, first_stamp).status_code == 409
    music = upload("music", "music.wav", wave_data, narration.json()["updated_at"])
    assert music.status_code == 200, music.text
    selected = {
        "voiceover": narration.json()["id"],
        "music": music.json()["id"],
        "updated_at": music.json()["updated_at"],
    }
    if medium == "video":
        selected["visual"] = state["media_assets"][0]["edition_asset_id"]
        selected["submission"] = {
            "title": "成片标题",
            "desc": "投稿简介",
            "tags": ["工作台", "实测"],
            "tid": 122,
        }
    assert (
        client.post(
            path + "/media-render", json={**selected, "music": selected.get("visual", 9999)}
        ).status_code
        == 422
    )
    assert (
        client.post(
            path.replace("/topics/1/", "/topics/2/") + "/media-render", json=selected
        ).status_code
        == 404
    )
    assert (
        client.post(
            path + "/media-render", json={**selected, "updated_at": first_stamp}
        ).status_code
        == 409
    )
    if medium == "podcast":
        selected.update(music=None, generate_music=True)
    rendered = client.post(path + "/media-render", json=selected)
    assert rendered.status_code == 200, rendered.text
    result = rendered.json()
    assert client.post(path + "/media-render", json=selected).json() == result
    assert result["duration"] == 0.5
    child_id = result["article_id"]
    download = client.get(f"/articles/{child_id}/download")
    assert download.status_code == 200, download.text[:60] if download.status_code != 200 else ""
    with ZipFile(io.BytesIO(download.content)) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert (
            manifest["source_article_id"] == master_id
            and manifest["source_edition_id"] == edition_id
        )
        assert manifest["source_revision"] == finalized["final"] and manifest["project_id"] == 1
        assert manifest["production"]["inputs"]["voiceover"]["id"] == selected["voiceover"]
        encoded = bundle.read("video.mp4" if medium == "video" else "01.mp3")
        if medium == "video":
            assert Image.open(io.BytesIO(bundle.read("cover.jpg"))).size == (960, 540)
            pack = json.loads(bundle.read("pack.json"))
            assert all(pack[k] == value for k, value in selected["submission"].items())
            assert json.loads(bundle.read("投稿信息.json")) == selected["submission"]
    stream = client.get(f"/articles/{child_id}/assets/{result['asset_id']}")
    assert stream.content == encoded and stream.headers["content-type"] == (
        "video/mp4" if medium == "video" else "audio/mpeg"
    )
    target = tmp_path / ("check.mp4" if medium == "video" else "check.mp3")
    target.write_bytes(encoded)
    tracks = ["-map", "0:a:0"] + (["-map", "0:v:0"] if medium == "video" else [])
    subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-i", str(target), *tracks, "-f", "null", "-"],
        check=True,
    )
    with factory() as db:
        assert (
            db.scalar(select(func.count(Article.id))) == 3
            and db.scalar(select(func.count(PublishJob.id))) == 0
        )
        inputs = db.scalars(select(Asset).where(Asset.article_id == edition_id)).all()
        assert len(inputs) == 3
        assert all(
            a.storage_kind == "agent_vault_v1" and Path(a.local_path).is_file() for a in inputs
        )
