from contextlib import contextmanager

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ai_ops.core.models import Base, Topic
from ai_ops.news import orca, sources, style, team, workflow


def test_platform_team_sync_uses_pinned_inbox_and_preserves_proposal(tmp_path, monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine) as s, s.begin():
            yield s

    monkeypatch.setattr(team, "session_scope", scope)
    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    with scope() as session:
        selected = Topic(name="已改名的项目")
        session.add(selected)
        session.flush()
        workflow.bind_project(session, selected.id)
    staff = {
        name: {
            "id": f"bot-{i}",
            "name": name,
            "role": role,
            "home": f"{i:08d}-0000-0000-0000-000000000000",
            "paused": False,
        }
        for i, (name, role) in enumerate(team.ROLES.items())
    }
    lead = staff["科技选题"]
    monkeypatch.setattr(team, "members", lambda: staff)
    code = "331897DC218B"

    def message(sender, subject, body):
        home = staff[sender]["home"]
        return {
            "kind": "message",
            "role": "user",
            "text": f"──── From: ORCA_SESSION_ID:{home.upper()} (orca_session_id:{home}) (status) ────\nSubject: {subject}\n{body}\n[Payload: metadata]",
        }

    messages = [
        message("商业本体研究员", code, "应计入人工复核"),
        message("商业案例核验员", code, "待实测"),
        message("科技选题", code, "其他角色"),
        message("商业本体研究员", code + " ABCDEF123456", "多个编号"),
        {**message("商业本体研究员", code, "不完整内容"), "shortened": True},
        message("商业案例核验员", "其他话题", "会话私有内容"),
    ]

    def history(home):
        assert home == staff["科技主笔"]["home"]
        return messages

    monkeypatch.setattr(orca, "history", history)
    proposal = {
        "code": code,
        "status": "awaiting_reply",
        "created_at": "2026-11-28",
        "route": "bot",
        "bot_id": lead["id"],
        "chat": lead["home"],
        "story": {"title": "财报", "source": "Google", "url": "https://example.org"},
    }
    for directory, p in [("bound", proposal), ("other", {**proposal, "route": "project_chat"})]:
        path = tmp_path / directory
        path.mkdir()
        workflow.save(path / "proposal.json", p)
    first = team.sync()
    topic_id = first["team"]["topic_id"]
    (item,) = first["items"]
    assert item["research"] == {"商业本体研究员": "应计入人工复核", "商业案例核验员": "待实测"}
    assert item["status"] == "awaiting_reply" and not item["drafts"] and item["brief"] is None
    assert "topic_id" not in workflow.load(tmp_path / "other" / "proposal.json")
    messages.clear()
    assert team.sync()["items"] == first["items"]
    with scope() as s:
        assert s.scalars(select(Topic.id)).all() == [topic_id]
    workflow.save(tmp_path / "bound" / "manifest.json", {"drafts": {"wechat": 12}})
    assert team.view()["items"][0]["drafts"] == {"wechat": 12}

    workflow.save(
        tmp_path / "notification.json",
        {"route": "bot", "bot": "科技选题", "bot_id": lead["id"], "chat": lead["home"]},
    )
    monkeypatch.setattr(orca, "current_chat", lambda: lead["home"])
    monkeypatch.setattr(orca, "decision", lambda p: None)
    p = {"status": "not_sent"}
    workflow.check_proposal(tmp_path / "next.json", p, here=True, retry_delivery=False)
    assert p["topic_id"] == topic_id and p["status"] == "awaiting_reply"


def test_team_article_staging_uses_platform_topic(tmp_path, monkeypatch):
    from ai_ops.news import editorial
    from ai_ops.core.models import Article

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine) as s, s.begin():
            yield s

    monkeypatch.setattr(workflow, "session_scope", scope)
    with scope() as s:
        s.add_all([Topic(name="科技热点"), Topic(name=team.NAME)])
        s.flush()
        topic_id = s.scalar(select(Topic.id).where(Topic.name == team.NAME))
    story = sources.Story(
        source="Google",
        title="news",
        url="https://example.org",
        published="2026-11-28",
        first_seen="2026-11-28",
        excerpt="",
    )
    copy = editorial.ArticleCopy(title="标题", body="正文")
    card = editorial.Card(heading="标题", text="测量", narration="口播")
    editions = editorial.Editions(wechat=copy, zhihu=copy, xhs=copy.model_dump(), cards=[card] * 3)
    ids = workflow.stage(tmp_path, story, editions, style.GENERIC, [], topic_id)
    assert ids == workflow.stage(tmp_path, story, editions, style.GENERIC, [], topic_id)
    with scope() as s:
        assert s.scalars(select(Article.topic_id)).all() == [topic_id] * 4
