import json
import sqlite3
from contextlib import closing
from pathlib import Path

from typer.testing import CliRunner

from ai_ops.cli import app as cli
from ai_ops.config import settings
from ai_ops.materials.state import MaterialState
from ai_ops.news.style import read_style
from ai_ops.personal_im.base import AssistantEvent
from ai_ops.personal_im.inbound import archive_assistant
from ai_ops.personal_im.store import Store
from ai_ops.profile.collect import github
from ai_ops.profile.publish import overview


def test_weekly_distill_uses_three_libraries_and_retains_prior_versions(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "im_assistant_owners", {"feishu": "ou_fixture"})
    store = Store(tmp_path)
    corpus = [
        ("old", "2026-11-20T12:00:00+00:00", "可以。"),
        ("current1", "2026-11-27T12:00:00+00:00", "其实可以。比如先测试，再确认！"),
        ("current2", "2026-11-28T12:00:00+00:00", "其实没问题。"),
        ("end", "2026-12-01T00:00:00+00:00", "边界样本"),
    ]
    for key, date, text in corpus:
        archive_assistant(AssistantEvent(channel="feishu", sender="ou_fixture", event_id=key,
                                         text=text, occurred_at=date), "fixture", store)

    media = tmp_path / "materials" / "inbox" / "camera.jpg"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"fixture")
    state = MaterialState(media.parents[1] / ".state" / "state.json")
    state.mark_synced("42", path="/authorized/camera.jpg", size=7, ctime=1795881600, kind="image", local_path=str(media))
    state.save()

    authorized_export = tmp_path / "authorized.json"
    authorized_export.write_text(json.dumps([{
        "id": "fav1", "action": "like", "occurred_at": "2026-11-27T00:00:00+00:00",
        "url": "https://www.bilibili.com/video/BVfixture", "title": "fixture",
        "author": "测试作者", "topics": ["测试主题"],
    }]))
    runner = CliRunner()
    command = ["profile", "import-taste", str(authorized_export), "--platform", "bilibili", "--owner", "fixture"]
    assert runner.invoke(cli, command).exit_code != 0
    assert json.loads(runner.invoke(cli, [*command, "--authorized"]).stdout)["added"] == 1
    assert json.loads(runner.invoke(cli, [*command, "--authorized"]).stdout)["added"] == 0

    def run(since, until):
        result = runner.invoke(cli, ["profile", "distill", "--since", since, "--until", until])
        assert result.exit_code == 0, result.exception
        return json.loads(result.stdout)

    previous = run("2026-11-17T00:00:00Z", "2026-11-24T00:00:00Z")
    current = run("2026-11-24T00:00:00Z", "2026-12-01T00:00:00Z")
    assert run("2026-11-24T00:00:00Z", "2026-12-01T00:00:00Z") == current
    latest = read_style(Path(current["files"]["peter-voice.json"]))
    assert latest["metrics"]["messages"] == 2
    assert latest["metrics"]["recurring_words"] == {"其实": 2}
    assert read_style(Path(previous["files"]["peter-voice.json"]))["metrics"]["messages"] == 1
    assert len(current["files"]) == 3
    data = overview(store)
    assert data["diff"]["counts"] == {"corpus": 1, "materials": 1, "taste": 1}
    assert data["diff"]["new_topics"] == [{"name": "测试主题", "count": 1}]
    assert data["recent"]["materials"][0]["source"] == "baidu_pan"
    assert data["libraries"]["materials"]["sources"][0]["capture_steps"] == [0]


def test_github_owner_and_private_stars_are_filtered(monkeypatch, tmp_path):
    star = {"starred_at": "2026-11-27T10:00:00Z", "repo": {
        "id": 42, "private": False, "full_name": "authors/public",
        "html_url": "https://github.com/authors/public", "owner": {"login": "authors"},
    }}
    calls = []

    def api(*args):
        calls.append(args)
        return json.dumps({"login": "fixture"}) if args == ("/user",) else json.dumps([[
            star, {**star, "repo": {**star["repo"], "private": True, "id": 99}},
        ]])

    monkeypatch.setattr(github, "api", api)
    assert github.collect(tmp_path, "fixture")["added"] == 1
    assert github.collect(tmp_path, "fixture")["added"] == 0
    assert "Accept: application/vnd.github.star+json" in calls[1]
    with Store(tmp_path).connect() as db:
        assert db.execute("SELECT COUNT(*) FROM taste_records").fetchone()[0] == 1


def test_existing_feishu_library_consumes_only_bot_verified_archives(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "profile_feishu_reference_owner", "ou_fixture")
    ref = tmp_path / "im" / "library.sqlite3"
    ref.parent.mkdir()
    with closing(sqlite3.connect(ref)) as db, db:
        db.executescript("""
            CREATE TABLE deliveries (id, channel, message_id, received_at, reply_at);
            CREATE TABLE entries (id, delivery_id, action, url, snapshot, tags);
            CREATE TABLE removed_entries (entry_id);
            INSERT INTO deliveries VALUES (1, 'feishu', 'signed', '2026-11-25 00:00:00', 0),
                (2, 'feishu', 'legacy', '2026-11-25 00:00:00', NULL);
            INSERT INTO entries VALUES (1, 1, 'forward', 'https://github.com/fixture/item',
                 '{"title":"Snapshot", "author":"Writer"}', '["methods"]'),
                (2, 2, 'forward', 'https://github.com/fixture/legacy', NULL, '[]');
        """)
    data = overview(Store(tmp_path))
    assert data["libraries"]["taste"]["total"] == 1
    assert data["recent"]["taste"][0]["title"] == "Snapshot"
    with closing(sqlite3.connect(ref)) as db:
        assert db.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 2
