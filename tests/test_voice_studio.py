import json
import sys

import pytest

from ai_ops.api import personal_editorial, voice_studio
from ai_ops.api.auth import require_loopback_browser
from ai_ops.api.main import app
from ai_ops.content import codex_voice
from ai_ops.core.models import Article, Topic
from tests import test_ui_auth_security as admin_tests

ui_app = admin_tests.ui_app


@pytest.fixture
def studio(ui_app):
    client, factory = ui_app
    with factory.begin() as db:
        topics = [Topic(name=name) for name in ("作者", "另一个项目")]
        db.add_all(topics)
        db.flush()
        ids = [t.id for t in topics]
    client.headers["X-API-Key"] = "prod-ui-secret"
    return client, factory, *ids


def test_samples_blind_reveal_and_version_provenance(studio, monkeypatch, tmp_path):
    client, _, topic, other = studio
    root = f"/topics/{topic}/voice-studio"
    files = tmp_path / "作者"
    files.mkdir()
    (files / "原作.md").write_text("先看现场。\n\n再讲原因。", encoding="utf-8")
    (files / "副本.txt").write_text("先看现场。再讲原因。", encoding="utf-8-sig")
    (files / "坏编码.txt").write_bytes(b"\xff")
    (files / "清单.csv").write_text("x,y")
    assert client.post(root + "/local-files", json={"path": str(files)}).status_code == 403
    app.dependency_overrides[require_loopback_browser] = lambda: None
    items = client.post(root + "/local-files", json={"path": str(files)}).json()
    assert len(items["issues"]) == len(items["samples"]) == 2
    calls = []

    async def fake(schema, instruction, payload):
        calls.append(payload)
        if schema == voice_studio.Findings:
            ref = next(iter(payload))
            return schema(findings=[{"rule": "从现场切入", "file": ref, "quote": "先看现场。"}])
        return schema(body=payload["新稿"] + payload["文风"])

    monkeypatch.setattr(voice_studio, "codex", fake)
    learned = client.post(root + "/analyze", json={"samples": items["samples"]}).json()
    assert len(learned["sources"]) == len(calls[0]) == 1
    assert learned["sources"][0]["examples"][0]["quote"] == "先看现场。"
    first = client.post(
        f"/news/writing-voices?topic_id={topic}", json={"name": "第一版", **learned}
    ).json()["version"]
    trial = {**learned, "baseline": first, "samples": items["samples"], "body": "先看现场。"}
    assert client.post(root + "/trials", json=trial).status_code == 422
    trial.update(body="一段独立试写。", rules="从动作开始")
    assert client.post(f"/topics/{other}/voice-studio/trials", json=trial).status_code == 404
    blind = client.post(root + "/trials", json=trial).json()
    assert set(blind) == {"id", "bodies"} and len(blind["bodies"]) == 2
    assert all(p["新稿"] == trial["body"] for p in calls[-2:])
    path = "/trials/" + blind["id"] + "/reveal"
    assert (
        client.post(f"/topics/{other}/voice-studio" + path, json={"choice": "A"}).status_code == 404
    )
    revealed = client.post(root + path, json={"choice": "neither"}).json()
    assert {v["label"] for v in revealed["variants"]} == {"当前版", "候选版"}
    assert all(v["diff"] for v in revealed["variants"])
    assert client.post(root + path, json={"choice": "A"}).status_code == 409
    assert client.post(root + path, json={"choice": "neither"}).json() == revealed
    trial["baseline"] = None
    both = client.post(root + "/trials", json=trial).json()["bodies"]
    assert trial["body"] in both


def test_verified_quotes_and_missing_cli(studio, monkeypatch):
    client, _, topic, _ = studio
    url = f"/topics/{topic}/voice-studio/analyze"
    payload = {"samples": [{"name": "样本", "body": "真实的一句话。"}]}

    async def invented(schema, *args):
        return schema(findings=[{"rule": "叙事", "file": "样本", "quote": "没有写过的原话。"}])

    with monkeypatch.context() as patch:
        patch.setattr(voice_studio, "codex", invented)
        assert "定位" in client.post(url, json=payload).json()["detail"]
    monkeypatch.setattr(codex_voice.shutil, "which", lambda key: None)
    assert "未找到 Codex CLI" in client.post(url, json=payload).json()["detail"]


@pytest.mark.asyncio
async def test_codex_adapter_through_temporary_executable(monkeypatch, tmp_path):
    stub = tmp_path / "codex_fixture.py"
    stub.write_text(
        "import json, os, sys\nfrom pathlib import Path\n"
        "assert 'read-only' in sys.argv and '--ephemeral' in sys.argv\n"
        "assert Path.cwd() != Path(__file__).parent\n"
        "assert 'hello sample' in sys.stdin.buffer.read().decode()\n"
        "assert 'API_KEY' not in os.environ\n"
        "Path(sys.argv[sys.argv.index('-o')+1]).write_text(json.dumps({'body':'ok'}),encoding='utf-8')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(codex_voice, "command", lambda: [sys.executable, str(stub)])
    monkeypatch.setenv("API_KEY", "private-fixture")
    assert json.loads(
        await codex_voice.CodexVoiceDriver().complete("Return JSON", "hello sample")
    ) == {"body": "ok"}


def test_learn_from_real_proposals_keeps_facts_and_projects_separate(studio, monkeypatch):
    client, factory, topic, other = studio
    with factory.begin() as db:
        articles = [
            Article(
                topic_id=t,
                title=f"测试第{i}篇",
                body=f"稿件{i}在12月1日发布。",
                content_type="long_article",
            )
            for i, t in enumerate([topic, topic, topic, other])
        ]
        db.add_all(articles)
        db.flush()
        ids = [a.id for a in articles]
    voice = {
        "name": "现场文风",
        "rules": "记录",
        "sources": [{"file": "代表作", "characters": 5, "content_sha256": "a" * 64}],
    }
    voices = {
        t: client.post(f"/news/writing-voices?topic_id={t}", json=voice).json()["version"]
        for t in (topic, other)
    }

    async def suggest(schema, instruction, data):
        return schema(changes=[{"paragraph": 1, "replacement": "值得注意的是，" + data["段落"][1]}])

    monkeypatch.setattr(personal_editorial, "generate", suggest)
    for i, aid in enumerate(ids):
        article = client.get(f"/articles/{aid}").json()
        url = f"/articles/{aid}/editorial"
        p = client.post(
            url + "/polish",
            json={"updated_at": article["updated_at"], "voice": voices[article["topic_id"]]},
        ).json()
        human = article["body"].replace("12月1日", "12月2日") if i == 0 else article["body"]
        final = client.post(
            url + "/finalize",
            json={"updated_at": p["updated_at"], "title": article["title"], "body": human},
        ).json()
        assert final["revisions"][final["final"]]["suggestion"]["body"].startswith("值得注意的是，")
    root = f"/topics/{topic}/voice-studio/edits"
    result = client.get(root).json()
    (candidate,) = result["candidates"]
    assert "值得注意的是" in candidate["rule"]
    assert {e["article_id"] for e in candidate["examples"]} == set(ids[:3])
    assert len(result["facts"]) == 1 and "12月2日" in result["facts"][0]["after"]
    assert not client.get(f"/topics/{other}/voice-studio/edits").json()["candidates"]
    assert client.post(root + "/" + candidate["id"] + "/ignore").is_success
    assert client.get(root).json()["candidates"] == []
    assert client.get(f"/news/writing-voices?topic_id={topic}").json()[0]["rules"] == voice["rules"]
