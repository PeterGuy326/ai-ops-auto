from contextlib import closing
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ai_ops.api.dependencies import get_session
from ai_ops.api.main import app
from ai_ops.config import settings
from ai_ops.core.models import Base, Topic
from ai_ops.news import orca, project_news, sources, team, workflow


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path/'main.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db, db.begin():
        db.add_all([Topic(id=1, name="食谱"), Topic(id=2, name="科技")])
    def sessions():
        with Session(engine) as db, db.begin():
            yield db
    monkeypatch.setattr(settings, "api_key", "project-news-tests")
    monkeypatch.setattr(workflow, "root", lambda: tmp_path / "tech-news")
    app.dependency_overrides[get_session] = sessions
    try:
        with closing(TestClient(app, headers={"X-API-Key":"project-news-tests"})) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_session)
        engine.dispose()


def test_project_feed_scan_manual_decision_and_rules_are_isolated(client, monkeypatch):
    calls = []
    async def read(http, name, url, headers=None):
        calls.append(url)
        return [sources.Story(name, "行业快讯", url+"/entry", datetime.now(UTC).isoformat(), "事件原文")], None, None
    monkeypatch.setattr(sources, "read_feed", read)
    for topic in (1, 2):
        assert client.get(f"/news/desk?topic_id={topic}").json()["feeds"] == []
        assert client.post(f"/news/sources?topic_id={topic}",json={"name":"自选","url":f"https://{topic}.example/rss"}).is_success
    calls.clear()
    assert client.post("/news/scan?topic_id=1").json()["found"] == 1
    assert calls == ["https://1.example/rss"]
    assert client.get("/news/desk?topic_id=2").json()["candidates"] == []
    item = client.get("/news/desk?topic_id=1").json()["candidates"][0]
    code = item["id"]
    assert item["status"] == "pending"
    with pytest.raises(project_news.CandidateNotApproved):
        project_news.approved_candidate(1, code)
    assert client.patch(f"/news/candidates/{code}?topic_id=2",json={"status":"approved"}).status_code == 404
    assert client.post("/news/candidates?topic_id=1",json={"title":"家常汤","summary":"豆腐做法"}).is_success
    assert client.put("/news/candidate-rules?topic_id=1",json={"criteria":"优先能复做","keywords":["豆腐","家常"]}).is_success
    ranked = client.get("/news/desk?topic_id=1").json()
    assert ranked["candidates"][0]["matches"] == ["豆腐","家常"]
    assert client.get("/news/desk?topic_id=2").json()["rules"]["keywords"] == []
    assert client.patch(f"/news/candidates/{code}?topic_id=1",json={"status":"approved"}).is_success
    first = project_news.approved_candidate(1, code)
    assert client.post("/news/scan?topic_id=1").is_success
    assert project_news.approved_candidate(1, code) == first
    assert client.get("/news/desk?topic_id=999").status_code == 404
    assert client.post("/news/editorial-line?topic_id=1",json={"line":"本项目"}).status_code == 422


def test_legacy_claim_preserves_data_and_requires_explicit_ownership(client):
    with sources.ledger(workflow.root()) as db:
        db.execute("UPDATE feeds SET enabled=0 WHERE name='Google'")
        db.execute("INSERT INTO stories VALUES('Google','https://example.org/a','旧报道','2026-01-01','正文','2026-01-02')")
    p = client.get("/news/legacy-subscriptions?topic_id=1").json()
    assert p["exists"] and p["sources"] == 3 and p["stories"] == 1 and p["owner"] is None
    assert {f["name"] for f in p["feeds"]} == set(sources.FEEDS)
    assert client.get("/news/desk?topic_id=1").json()["feeds"] == []
    assert client.post("/news/legacy-subscriptions/claim?topic_id=1").json()["imported"]
    assert not client.post("/news/legacy-subscriptions/claim?topic_id=1").json()["imported"]
    assert client.post("/news/legacy-subscriptions/claim?topic_id=2").status_code == 409
    assert client.get("/news/legacy-subscriptions?topic_id=2").json()["feeds"] == []
    desk = client.get("/news/desk?topic_id=1").json()
    assert len(desk["candidates"]) == 1 and desk["candidates"][0]["status"] == "pending"
    assert not next(f for f in desk["feeds"] if f["name"]=="Google")["enabled"]
    assert client.get("/news/desk?topic_id=2").json()["candidates"] == []
    with sources.ledger(workflow.root()) as db:
        assert db.execute("SELECT first_seen FROM stories").fetchone()[0] == "2026-01-02"


def test_handoffs_and_legacy_approved_material_stay_in_their_project(client, monkeypatch):
    lead = "a0000000-0000-0000-0000-000000000001"
    def members(group, roles):
        assert group == "编辑群" and roles == {"主编":"交接"}
        return {"主编":{"home":lead}}
    monkeypatch.setattr(team, "members", members)
    body = {"group":"编辑群", "roles":{"主编":"交接"}, "recipient":"主编", "repository":"org/research"}
    assert client.get("/news/project-binding?topic_id=1").json() == {"enabled": False}
    assert client.put("/news/project-binding?topic_id=1",json=body).is_success
    assert client.get("/news/project-binding?topic_id=1").json() == {"enabled": True}
    assert client.get("/news/desk?topic_id=1").json()["collaboration_enabled"]
    assert not client.get("/news/desk?topic_id=2").json()["collaboration_enabled"]
    mine = client.post("/news/candidates?topic_id=1",json={"title":"选题一"}).json()["id"]
    theirs = client.post("/news/candidates?topic_id=2",json={"title":"选题二"}).json()["id"]
    def history(home):
        assert home == lead
        return [{"kind":"message", "role":"user", "text":
            f"──── From: ORCA_SESSION_ID:{lead} (orca_session_id:{lead}) (status) ────\nSubject: {code}\n已核实\n[Payload: end]"}
            for code in (mine, theirs)]
    monkeypatch.setattr(orca, "history", history)
    assert client.post("/news/team/sync?topic_id=1").is_success
    assert project_news.candidate(1, mine)["handoffs"] == {"主编":"已核实"}
    assert project_news.candidate(2, theirs)["handoffs"] == {}
    assert client.post("/news/team/sync?topic_id=2").status_code == 422
    assert client.get("/news/github?topic_id=2").json() is None
    assert client.put("/news/project-binding?topic_id=1",json={"group":"","roles":{},"recipient":"","repository":""}).is_success
    assert client.get("/news/project-binding?topic_id=1").json() == {"enabled": False}
    old = workflow.root() / "old-package"
    old.mkdir(parents=True)
    proposal = {"story":{"source":"旧科技源","url":"https://example.org/report","title":"已认领旧题"},
                "code":"123456789ABC", "status":"approved","created_at":"2025-10-01", "decided_at":"2025-10-02"}
    workflow.save(old/"proposal.json", proposal)
    with pytest.raises(project_news.CandidateMissing):
        project_news.approved_candidate(1,"orca-123456789ABC")
    workflow.save(old/"proposal.json", {**proposal, "topic_id":1})
    assert project_news.approved_candidate(1,"orca-123456789ABC")["title"] == "已认领旧题"
    with pytest.raises(project_news.CandidateMissing):
        project_news.approved_candidate(2,"orca-123456789ABC")


def test_project_cli_and_poll_use_the_scoped_ledger(client, monkeypatch):
    from contextlib import contextmanager
    from typer.testing import CliRunner
    from ai_ops.cli import app as cli
    from ai_ops.core import db as db_module

    monkeypatch.setattr(db_module, "session_scope", contextmanager(app.dependency_overrides[get_session]))
    runner = CliRunner()
    assert runner.invoke(cli, ["news","suggest","CLI 选题","--topic-id","1"]).exit_code == 0
    assert runner.invoke(cli, ["news","watch","--topic-id","2","--scan-only","--once"]).exit_code == 0
    assert runner.invoke(cli, ["news","watch","--topic-id","2","--draft","--once"]).exit_code != 0
    assert runner.invoke(cli, ["news","sources","--topic-id","999"]).exit_code != 0
    assert client.get("/news/desk?topic_id=1").json()["candidates"][0]["title"] == "CLI 选题"
    assert client.get("/news/desk?topic_id=2").json()["candidates"] == []
    assert not (workflow.root()/"subscriptions.db").exists()
