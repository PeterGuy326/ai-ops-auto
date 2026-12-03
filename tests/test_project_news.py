from contextlib import closing
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ai_ops.api.dependencies import get_session
from ai_ops.api.main import app
from ai_ops.config import settings
from ai_ops.core.models import Article, Base, PublishJob, Topic
from ai_ops.news import editorial, orca, project_news, project_selection, sources, team, workflow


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
    output = runner.invoke(cli, ["news","watch","--topic-id","2","--draft","--once"])
    assert output.exit_code == 0 and '"status":"idle"' in output.stdout.replace(" ", "")
    assert runner.invoke(cli, ["news","sources","--topic-id","999"]).exit_code != 0
    assert client.get("/news/desk?topic_id=1").json()["candidates"][0]["title"] == "CLI 选题"
    assert client.get("/news/desk?topic_id=2").json()["candidates"] == []
    assert not (workflow.root()/"subscriptions.db").exists()


def test_series_recommendation_uses_gap_and_poll_never_approves(client, monkeypatch):
    from contextlib import contextmanager
    from typer.testing import CliRunner
    from ai_ops.cli import app as cli
    from ai_ops.core import db as db_module

    sessions = contextmanager(app.dependency_overrides[get_session])
    monkeypatch.setattr(db_module, "session_scope", sessions)
    current = datetime.now(UTC).isoformat()

    async def feed(http, name, url, headers=None):
        return [
            sources.Story(name, "落地教程", "https://example.org/practice", current, "可跑工具"),
            sources.Story(name, "开源工具", "https://example.org/oss", current, "公开发布"),
            sources.Story(name, "已发 材料！", "https://example.org/duplicate", current, "新推送"),
            sources.Story(name, "开源工具!", "https://example.org/oss?utm_source=feed", current, "重复链接"),
        ], None, None

    monkeypatch.setattr(sources, "read_feed", feed)
    calls = []

    async def model(schema, system, payload, **kwargs):
        calls.append(schema)
        if schema is project_selection.Assessment:
            return schema(items=[{"id": row["id"], "series": [
                "ai-practice" if row["title"] == "落地教程" else "open-source"
            ], "eligible": True, "reason": "有具体可核对的变化"} for row in payload["候选"]])
        assert payload["选题"]["title"] == "开源工具"
        return schema(title="开源工具母稿", body="根据发布说明写的母稿。")

    monkeypatch.setattr(editorial, "structured", model)
    with sessions() as db:
        old = Article(topic_id=1, title="已发材料", status="draft", content_type="long_article",
                      extra={"platform_archive": {"url":"https://example.org/archive"},
                             "series":["ai-practice","workplace"]})
        db.add(old)
        db.flush()
        fixture_id = old.id
    p = client.get("/news/series?topic_id=1").json()
    assert p["published_total"] == 1
    assert {entry["id"]: entry["actual"] for entry in p["series"]}["ai-practice"] == 50
    assert client.put(f"/news/series/{fixture_id}?topic_id=2",json={"tags":["news"]}).status_code == 404
    assert client.put(f"/news/series/{fixture_id}?topic_id=1",json={"tags":["news","invalid"]}).status_code == 422

    assert client.post("/news/sources?topic_id=1",json={"name":"公告","url":"https://example.org/rss"}).is_success
    assert client.put("/news/project-policy?topic_id=1",json={"mode":"autonomous"}).is_success
    runner = CliRunner()
    due = ["news","due","--topic-id","1"]
    run = ["news","watch","--topic-id","1","--draft","--once"]
    assert runner.invoke(cli, due).exit_code == 0
    items = client.get("/news/desk?topic_id=1").json()["candidates"]
    assert [item["title"] for item in items] == ["开源工具","落地教程"]
    assert runner.invoke(cli, run).exit_code == 0
    assert calls == [project_selection.Assessment]
    picked = client.get("/news/desk?topic_id=1").json()["candidates"][0]
    assert picked["offered_at"] and picked["status"] == "pending"
    code = picked["id"]
    edit = f"/news/candidates/{code}"
    assert client.post(edit+"/quick-draft?topic_id=1").status_code == 409
    assert client.patch(edit+"?topic_id=1",json={"status":"approved","request_draft":True}).is_success
    assert runner.invoke(cli, due).exit_code == 0
    result = runner.invoke(cli, run)
    assert result.exit_code == 0, result.stdout
    assert calls == [project_selection.Assessment, editorial.ArticleCopy]
    view = client.get("/news/desk?topic_id=1").json()
    [draft] = [item["draft_id"] for item in view["candidates"] if item["draft_id"]]
    assert client.post(edit+"/quick-draft?topic_id=1").json()["article_id"] == draft
    assert calls == [project_selection.Assessment, editorial.ArticleCopy]
    article = client.get(f"/articles/{draft}").json()
    assert article["status"] == "draft" and article["extra"]["series"] == ["open-source"]
    assert client.post(f"/articles/{draft}/transition?target=ready").status_code == 400
    assert client.post(f"/articles/{draft}/approve").status_code == 400
    with sessions() as db:
        assert db.query(PublishJob).count() == 0
    assert client.get("/news/desk?topic_id=2").json()["candidates"] == []


def test_author_modes_and_empty_selection(client, monkeypatch):
    from contextlib import contextmanager
    from typer.testing import CliRunner
    from ai_ops.cli import app as cli
    from ai_ops.core import db as db_module

    sessions = contextmanager(app.dependency_overrides[get_session])
    monkeypatch.setattr(db_module, "session_scope", sessions)
    runner = CliRunner()
    due = ["news","due","--topic-id","1"]
    assert runner.invoke(cli, due).exit_code == 1
    primary = client.post("/news/candidates?topic_id=1",json={"title":"只写这个"}).json()["id"]
    other = client.post("/news/candidates?topic_id=1",json={"title":"另一题"}).json()["id"]
    assert client.put("/news/project-policy?topic_id=1",json={"mode":"pinned","candidate_id":primary}).is_success
    assert runner.invoke(cli, due).exit_code == 1
    assert client.patch(f"/news/candidates/{other}?topic_id=1",json={"status":"approved"}).status_code == 409
    assert [item["id"] for item in client.get("/news/desk?topic_id=1").json()["candidates"]] == [primary]
    assert client.patch(f"/news/candidates/{primary}?topic_id=1",json={"status":"approved"}).is_success
    assert client.put("/news/project-policy?topic_id=1",json={"mode":"autonomous"}).is_success
    result = runner.invoke(cli, due)
    assert result.exit_code == 1
    assert client.get("/news/desk?topic_id=1").json()["poll"]["message"] == "今日无符合路线的题"
    assert client.get("/news/automation?topic_id=1").json()["state"] == "unbound"


def test_news_review_gate_uses_shared_route_and_expires_on_route_change(client, monkeypatch):
    from ai_ops.news import editorial_line

    code = client.post("/news/candidates?topic_id=1",json={"title":"确认题"}).json()["id"]
    route = f"/news/candidates/{code}"
    assert client.patch(route+"?topic_id=1",json={"status":"approved"}).is_success

    async def draft_model(schema, system, payload, **kwargs):
        return schema(title="确认题母稿", body="经过人工确认的新闻草稿。")

    async def review_model(schema, system, payload, **kwargs):
        assert "系列与占比" in payload["设置"]["editorial_line"]
        return schema(conforms=True, column=None, reason="已核对", suggestion="")

    monkeypatch.setattr(editorial, "structured", draft_model)
    monkeypatch.setattr("ai_ops.api.project_writing.generate", review_model)
    article_id = client.post(route+"/quick-draft?topic_id=1").json()["article_id"]
    detail = client.get(f"/articles/{article_id}").json()
    review = f"/topics/1/writing-review/{article_id}"
    assert client.post(review,json={"updated_at":detail["updated_at"]}).is_success
    list_review = "/topics/1/writing-review"
    assert client.get(list_review).json()["items"][0]["stale"] is False
    before = editorial_line.read_line()
    monkeypatch.setattr(editorial_line, "read_line", lambda: before + "\n审核新规则")
    assert client.get(list_review).json()["items"][0]["stale"] is True
    assert client.post(f"/articles/{article_id}/approve").status_code == 400
