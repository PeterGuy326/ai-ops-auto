"""Regressions for persistent subscriptions, RSS replay and speaker attribution."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import pytest

from ai_ops.news import sources, style

RSS = """<rss><channel><item><title>Chip release</title><link>https://example.org/event#top</link>
<pubDate>{}</pubDate><description>Official announcement</description></item></channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>News</title>
<link href="/report"/><published>2026-11-23T13:55:00Z</published></entry></feed>"""


@pytest.fixture()
def news_projects(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from ai_ops.core.models import Base, Topic
    from ai_ops.news import workflow

    engine = create_engine("sqlite:///" + (tmp_path / "projects.db").as_posix())
    Base.metadata.create_all(engine)
    @contextmanager
    def scope():
        with Session(engine) as session, session.begin():
            yield session
    with scope() as session:
        session.add_all([Topic(name="科技热点"), Topic(name="另一项目")])
    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    monkeypatch.setattr(workflow, "session_scope", scope)
    try:
        yield scope
    finally:
        engine.dispose()


async def test_conditional_poll_replays_original_detection_without_reenabling_source(
    monkeypatch, tmp_path
):
    now = datetime.now(UTC)
    item = RSS.format(format_datetime(now - timedelta(minutes=10))).encode()
    seen_headers = []

    async def read(client, name, url, headers):
        seen_headers.append(headers)
        if headers:
            return None, None, None
        return sources.from_feed(name, item), "revision", None

    monkeypatch.setattr(sources, "read_feed", read)
    with sources.ledger(tmp_path) as db:
        db.execute("UPDATE feeds SET enabled=0 WHERE name != 'NVIDIA'")
    first, errors = await sources.discover(tmp_path, 2)
    repeated, _ = await sources.discover(tmp_path, 2, "CHIP")
    assert not errors
    assert first == repeated and len(first) == 1 and first[0].first_seen
    assert first[0].url == "https://example.org/event"
    assert seen_headers == [{}, {"If-None-Match": "revision"}]
    with sources.ledger(tmp_path) as db:
        assert db.execute("SELECT count(*) FROM stories").fetchone()[0] == 1
        db.execute("UPDATE feeds SET enabled=0")
    assert await sources.discover(tmp_path, 2) == ([], {})


async def test_approved_legacy_proposal_requires_owner_before_capture_and_can_be_claimed(news_projects, tmp_path, monkeypatch):
    from dataclasses import asdict
    from ai_ops.news import workflow

    story = sources.from_feed("source", ATOM, "https://example.org/feed")[0]
    directory = workflow.package_dir(story, style.GENERIC, None)
    directory.mkdir()
    path = directory / "proposal.json"
    proposal = {"code":"123456ABCDEF", "story":asdict(story), "status":"approved"}
    workflow.save(path, proposal)
    monkeypatch.setattr(workflow, "require_database_at_head", lambda: None)
    monkeypatch.setattr(workflow, "check_proposal", lambda *args: None)
    with news_projects() as db:
        workflow.bind_project(db, 1)
    with pytest.raises(workflow.ProjectRequired):
        await workflow.produce(story, style.GENERIC, None)
    assert workflow.load(path)["needs_project"] and not (directory / "story.json").exists()
    with news_projects() as db:
        assert workflow.claim_project(db, proposal["code"], 2)["topic_id"] == 2
        assert workflow.claim_project(db, proposal["code"], 2)["topic_id"] == 2
        with pytest.raises(ValueError, match="已属于其他项目"):
            workflow.claim_project(db, proposal["code"], 1)
    assert workflow.load(path)["topic_id"] == 2 and "needs_project" not in workflow.load(path)


def test_legacy_staged_article_owner_can_be_recovered_but_not_reassigned(news_projects, tmp_path):
    from ai_ops.core.models import Article
    from ai_ops.news import workflow

    path = tmp_path / "retained-package" / "proposal.json"
    path.parent.mkdir()
    p = {"code":"123456ABCDEF","story":{"url":"https://example.org/report"}}
    workflow.save(path, p)
    with news_projects() as db:
        db.add(Article(topic_id=2, title="归档旧稿", content_type="long_article", extra={
            "_tech_news":{"package":path.parent.name, "source_url":p["story"]["url"], "edition":"wechat"}
        }))
    with news_projects() as db:
        with pytest.raises(ValueError, match="冲突"):
            workflow.claim_project(db, p["code"], 1)
        assert workflow.resolve_proposal_project(db, path, p) == 2
    assert workflow.load(path)["topic_id"] == 2


def test_legacy_team_requires_matching_home_and_bot_before_inheriting_its_project(news_projects, tmp_path):
    from ai_ops.news import workflow

    workflow.save(tmp_path / "team.json", {"topic_id":2,"lead_home":"private-home","lead_bot_id":"native-bot"})
    path = tmp_path/"legacy" / "proposal.json"
    path.parent.mkdir()
    row = {"code":"123456ABCDEF","route":"bot","chat":"private-home","bot_id":"native-bot",
           "story":{"url":"https://example.org/work"}}
    workflow.save(path, row)
    with news_projects() as db:
        with pytest.raises(ValueError, match="冲突"):
            workflow.claim_project(db, row["code"], 1)
        assert workflow.resolve_proposal_project(db, path, row) == 2
        row.pop("topic_id")
        row["bot_id"] = "another-bot"
        workflow.save(path, row)
        with pytest.raises(workflow.ProjectRequired):
            workflow.resolve_proposal_project(db, path, row)


def test_atom_and_invalid_subscription():
    result = sources.from_feed("source", ATOM, "https://example.org/feed")
    assert result[0].published == "2026-11-23T13:55:00+00:00"
    assert result[0].url == "https://example.org/report"
    with pytest.raises(ValueError, match="RSS"):
        sources.from_feed("bad", b"<html></html>")


def test_style_pages_use_only_confirmed_speaker(tmp_path, monkeypatch):
    def read(command, meeting, profile, cursor=""):
        if command == "summary":
            return {}
        return {
            "hasNext": not cursor,
            "nextToken": "2" if not cursor else "",
            "paragraphList": [
                {"nickName": "发言人 2", "paragraph": "私有客户与合同金额。"},
                {"nickName": "发言人 1", "paragraph": "比如怎么做。首先看需求。所以可以这样。"},
            ],
        }

    monkeypatch.setattr(style, "minutes", read)
    path = style.learn_style("meeting", "发言人 1", "已确认", "", tmp_path)
    profile = style.read_style(path)
    assert profile["turns"] == 2 and profile["sentences"] == 6
    assert set(profile["modes"]) == {"brief", "analysis", "spoken"}
    assert "私有客户" not in path.read_text() and "首先看需求" not in path.read_text()
    with pytest.raises(ValueError, match="少于"):
        style.learn_style("meeting", "未知", "未知", "", tmp_path)


def test_cached_package_stages_once_and_supplies_publishable_cover(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from ai_ops.core.models import Article, Base, Topic
    from ai_ops.news import editorial, workflow
    from ai_ops.publishers.wechat_mp_api import WechatMpApiPublisher
    from ai_ops.scheduler.worker import _build_content
    from PIL import Image

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine) as session, session.begin():
            yield session

    monkeypatch.setattr(workflow, "session_scope", scope)
    story = sources.from_feed("source", ATOM, "https://example.org/feed")[0]
    a = editorial.ArticleCopy(title="一条新闻", body="官方公告摘要")
    c = editorial.Card(heading="标题", text="文字", narration="口播")
    editions = editorial.Editions(wechat=a, zhihu=a, xhs=a.model_dump(), cards=[c] * 3)
    directory = tmp_path / story.key
    directory.mkdir()
    Image.new("RGB", (100, 60)).save(directory / "cover.jpg")
    shots = [directory / "card-01.png"]
    with scope() as session:
        topic = Topic(name="原平台项目")
        session.add(topic)
        session.flush()
        owner = topic.id
    with pytest.raises(workflow.ProjectRequired):
        workflow.stage(directory, story, editions, style.GENERIC, shots)
    first = workflow.stage(directory, story, editions, style.GENERIC, shots, owner)
    assert workflow.stage(directory, story, editions, style.GENERIC, shots, owner) == first
    with scope() as session:
        articles = session.scalars(select(Article)).all()
        assert len(articles) == 4 and all(a.status == "draft" for a in articles)
        content = _build_content(session.get(Article, first["wechat"]))
        assert content.extra == {"content_source_url": story.url}
        assert Path(content.images[0]).is_file()
        publisher = WechatMpApiPublisher()
        assert publisher._validate_content(content) is None
        assert publisher._validate_cover(content.images[0])[1] is None


@pytest.mark.parametrize("brief", [None, "验证指定页读取是否改变财报核验的总成本。"])
async def test_orca_proposal_persists_and_only_original_chat_can_release_production(
    tmp_path, monkeypatch, brief, news_projects
):
    from ai_ops.news import orca, workflow

    story = sources.from_feed("NVIDIA", ATOM, "https://example.org/feed")[0]
    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    with news_projects() as session:
        workflow.bind_project(session, 2)
    chat = "cf1d3aac-7de0-4304-8c73-83a4fb0f612c"
    replies = []
    sends = []
    readable_chat = chat
    available = False

    def fake_call(*args, body=None):
        if args[:2] == ("bot", "list"):
            return {"bots": [{"id": "bot-1", "name": "科技选题"}] if available else []}
        if args[:2] == ("bot", "chats"):
            return {"chats": [{"id": chat, "home": True, "closed": False}]}
        if args[:2] == ("orchestration", "send"):
            assert chat in args and "bot:bot-1" in args and "news review" in body
            sends.append(body)
            return {"message": {"id": "sent-1", "subject": args[args.index("--subject") + 1]}}
        assert args[:3] == ("agent", "read", f"orca_session_id:{chat}")
        return {
            "kind": "chat",
            "source": "chat",
            "orcaSessionId": readable_chat,
            "entries": replies,
        }

    monkeypatch.setattr(orca, "call", fake_call)
    result = await workflow.produce(story, style.GENERIC, brief=brief)
    directory = workflow.package_dir(story, style.GENERIC, None)
    code = result["code"]
    assert result["status"] == "not_sent" and result["error"]
    assert not (directory / "story.json").exists()

    available = True
    assert (await workflow.review(code))["status"] == "awaiting_reply"
    if brief:
        assert brief in result["notice"] and brief in sends[0]
    with pytest.raises(ValueError, match="原送审说明"):
        await workflow.produce(story, style.GENERIC, brief="换个口径")
    approve = f"同意 {code}"
    replies.extend(
        [
            {"kind": "message", "role": "assistant", "text": approve},
            {"kind": "question", "role": "user", "text": approve},
            {"kind": "message", "role": "user", "text": f"引用：{approve}"},
            {"kind": "message", "role": "user", "text": approve, "shortened": True},
            {"kind": "message", "role": "user", "text": "同意 DEADBEEF"},
        ]
    )
    assert (await workflow.review(code))["status"] == "awaiting_reply"
    replies.append({"kind": "message", "role": "user", "text": approve})
    readable_chat = "f0000000-0000-0000-0000-000000000000"
    assert (await workflow.review(code))["error"]
    assert len(sends) == 1 and not (directory / "story.json").exists()

    readable_chat = chat
    monkeypatch.setattr(workflow, "require_database_at_head", lambda: None)
    model_calls = []

    async def capture(story, directory, case_url):
        (directory / "source.png").touch()
        return {"evidence": "official"}

    async def write(story, evidence, profile, stats, **kwargs):
        model_calls.append((evidence, profile, kwargs))
        from ai_ops.news import editorial

        a = editorial.ArticleCopy(title="一条新闻", body="官方公告摘要")
        c = editorial.Card(heading="标题", text="文字", narration="口播")
        return editorial.Editions(wechat=a, zhihu=a, xhs=a.model_dump(), cards=[c] * 3)

    monkeypatch.setattr(workflow.media, "capture", capture)
    monkeypatch.setattr(workflow.editorial, "write_editions", write)
    monkeypatch.setattr(workflow.editorial, "performance", lambda *, topic_id: {"topic_id": topic_id})
    monkeypatch.setattr(workflow.media, "cards", lambda *args: [])
    monkeypatch.setattr(workflow.media, "render_video", lambda *args: 42)
    monkeypatch.setattr(workflow, "stage", lambda *args: {"wechat": 1})
    done = await workflow.produce(story, {**style.GENERIC, "name": "different"})
    assert done["approval"]["code"] == code and done["style"] == style.GENERIC["name"]
    assert done == await workflow.review(code)
    assert model_calls == [("official", style.GENERIC, {"brief": brief} if brief else {})]
    assert len(sends) == 1


async def test_orca_skipped_and_uncertain_do_not_redeliver(tmp_path, monkeypatch):
    from ai_ops.news import orca, workflow

    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    monkeypatch.setattr(orca, "destination", lambda name: ("bot1", "fixed-chat"))
    replies = []
    attempts = []

    def deliver(p):
        attempts.append(p["code"])
        raise orca.OrcaUnavailable("回执超时")

    monkeypatch.setattr(orca, "deliver", deliver)
    monkeypatch.setattr(orca, "history", lambda chat: replies)
    story = sources.from_feed("NVIDIA", ATOM, "https://example.org/feed")[0]
    result = await workflow.produce(story, style.GENERIC)
    code = result["code"]
    assert result["status"] == "delivery_uncertain"
    assert (await workflow.review(code))["status"] == "delivery_uncertain"
    replies.append({"kind": "message", "role": "user", "text": f"跳过 {code}"})
    assert (await workflow.review(code))["status"] == "skipped"
    replies[:] = [{"kind": "message", "role": "user", "text": f"同意 {code}"}]
    assert (await workflow.review(code))["status"] == "skipped"
    assert not list(tmp_path.glob("*/story.json")) and attempts == [code]


async def test_watch_offers_every_candidate_while_awaiting_replies(tmp_path, monkeypatch):
    from dataclasses import replace
    from ai_ops.news import orca, workflow

    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    first = sources.from_feed("NVIDIA", ATOM, "https://example.org/feed")[0]
    second = replace(first, url=first.url + "/2")
    sent = []

    async def scan(hours):
        return [first, second], {}

    monkeypatch.setattr(workflow, "scan", scan)
    monkeypatch.setattr(orca, "destination", lambda name: ("bot1", "fixed-chat"))
    monkeypatch.setattr(orca, "deliver", lambda p: sent.append(p["code"]) or "sent")
    monkeypatch.setattr(orca, "history", lambda chat: [])
    await workflow.poll(draft=False)
    assert not sent
    await workflow.poll(draft=True)
    await workflow.poll(draft=True)
    assert len(set(sent)) == len(sent) == 2 and not list(tmp_path.glob("*/story.json"))


async def test_orca_explicit_delivery_retry_reuses_destination_and_request(tmp_path, monkeypatch):
    from ai_ops.news import orca, workflow

    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    monkeypatch.setattr(orca, "destination", lambda name: ("bot1", "pinned"))
    monkeypatch.setattr(orca, "history", lambda chat: [])
    attempts = []

    def deliver(p):
        attempts.append((p["bot_id"], p["chat"], p["request_id"]))
        if len(attempts) == 1:
            raise orca.OrcaUnavailable("未收到回执")
        return "sent1"

    monkeypatch.setattr(orca, "deliver", deliver)
    story = sources.from_feed("NVIDIA", ATOM, "https://example.org/feed")[0]
    result = await workflow.produce(story, style.GENERIC)
    code = result["code"]
    assert result["status"] == "delivery_uncertain"
    assert (await workflow.review(code))["status"] == "delivery_uncertain"
    assert (await workflow.review(code, retry_delivery=True))["status"] == "awaiting_reply"
    assert (await workflow.review(code, retry_delivery=True))["status"] == "awaiting_reply"
    assert len(attempts) == 2 and attempts[0] == attempts[1]


def test_direct_offer_requires_matching_receipt_and_owner_context(monkeypatch):
    from ai_ops.news import orca

    code = "ABCDEF112233"
    chat = "cf1d3aac-7de0-4304-8c73-83a4fb0f612c"
    target = "orca_session_id:" + chat
    proposal = {
        "code": code,
        "route": "project_chat",
        "chat": chat,
        "case_url": None,
        "style": style.GENERIC,
        "request_id": "request",
        "story": {
            "url": "https://example.org/t",
            "title": "题",
            "published": "2026-11-28",
            "source": "Google",
        },
    }
    receipt_target = target

    def send(*args, body):
        assert target in args and "status" in args and "--chat" not in args
        assert proposal["story"]["url"] in body
        return {
            "message": {
                "subject": "科技选题 " + code,
                "id": "msg_abcdefabcdef",
                "to_handle": receipt_target,
            }
        }

    monkeypatch.setattr(orca, "call", send)
    proposal["message_id"] = orca.deliver(proposal)
    receipt_target = "other"
    with pytest.raises(orca.OrcaUnavailable):
        orca.deliver(proposal)

    def msg(role, text):
        return {"kind": "message", "role": role, "text": text}

    offer = msg("assistant", orca.notice(proposal))
    native = msg(
        "user",
        f"──── From: {target}\nSubject: 科技选题 {code}\n{orca.notice(proposal)}\n[Reply: orca orchestration reply --id msg_abcdefabcdef --from {target}]",
    )
    approve = msg("user", "把这个题做成草稿")
    for previous in (native, offer):
        assert orca.decision(proposal, entries=[previous, approve]) == "approved"
        assert proposal["approval_evidence"]["match"] == "single_offer"
    for entries in (
        [native],
        [approve],
        [offer, msg("user", "继续")],
        [offer, msg("user", "明天的内容上到草稿给我看一下")],
        [msg("assistant", offer["text"] + " 或同意 123443211234"), approve],
        [offer, msg("assistant", "另一件事"), approve],
        [{**offer, "shortened": True}, approve],
        [msg("user", native["text"].replace("msg_abcdefabcdef", "other")), approve],
    ):
        assert orca.decision(proposal, entries=entries) is None


async def test_attached_case_reaches_model_and_only_approved_story_stages(tmp_path, monkeypatch, news_projects):
    from PIL import Image
    from ai_ops.news import editorial, orca, workflow

    directory = tmp_path / "news"
    monkeypatch.setattr(workflow, "root", lambda: directory)
    with news_projects() as session:
        workflow.bind_project(session, 1)
    monkeypatch.setattr(orca, "current_chat", lambda: "cf1d3aac-7de0-4304-8c73-83a4fb0f612c")
    binding = workflow.bind_chat()
    monkeypatch.setattr(
        orca, "deliver", lambda p: "receipt" if p["chat"] == binding["chat"] else None
    )
    replies = []
    monkeypatch.setattr(orca, "history", lambda chat: replies)
    story = sources.from_feed("NVIDIA", ATOM, "https://example.org/feed")[0]
    delivered = []
    monkeypatch.setattr(
        orca, "deliver_drafts", lambda r: delivered.append(r["drafts"]) or "article-receipt"
    )
    p = await workflow.produce(story, style.GENERIC, offer_only=True)
    code = p["code"]
    evidence = tmp_path / "note.md"
    evidence.write_text("本机两次测试，只记录两次实际结果。", encoding="utf-8")
    photo = tmp_path / "test.png"
    Image.new("RGB", (16, 12), "red").save(photo)
    first = workflow.attach_case(code, evidence, photo)
    assert workflow.attach_case(code, evidence, photo) == first
    evidence.write_text("更换实验", encoding="utf-8")
    with pytest.raises(ValueError, match="不同"):
        workflow.attach_case(code, evidence, photo)

    async def no_new(hours):
        return [], {}

    monkeypatch.setattr(workflow, "scan", no_new)
    assert not await workflow.due()
    replies.append({"kind": "message", "role": "user", "text": f"同意 {code}"})
    assert await workflow.due()

    async def capture(story, dest, case):
        (dest / "source.png").touch()
        return {"evidence": "官方来源"}

    async def write(story, evidence, profile, stats, *, case_evidence):
        assert evidence == "官方来源" and case_evidence.startswith("本机两次")
        article = {"title": "样稿", "body": "测试正文"}
        return editorial.Editions(
            wechat=article,
            zhihu=article,
            xhs=article,
            cards=[{"heading": "观察", "text": "实测", "narration": "记录两次"}] * 3,
        )

    def stage(dest, *args):
        assert (dest / "case.png").is_file()
        return {"wechat": 1}

    monkeypatch.setattr(workflow, "require_database_at_head", lambda: None)
    monkeypatch.setattr(workflow.media, "capture", capture)
    monkeypatch.setattr(workflow.editorial, "write_editions", write)
    monkeypatch.setattr(workflow.editorial, "performance", dict)
    monkeypatch.setattr(workflow.media, "cards", lambda *args: [])
    monkeypatch.setattr(workflow.media, "render_video", lambda *args: 12.4)
    monkeypatch.setattr(workflow, "stage", stage)
    await workflow.poll(draft=True)
    result = await workflow.review(code)
    assert result["drafts"] == {"wechat": 1} and not await workflow.due()
    assert delivered == [{"wechat": 1}] and result["draft_notice"]["status"] == "sent"
    with pytest.raises(ValueError, match="尚未开始制作"):
        workflow.attach_case(code, evidence, photo)


def test_editorial_counts_only_matching_24h_window_and_keeps_missing_visible(monkeypatch):
    from contextlib import contextmanager
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from ai_ops.core import db
    from ai_ops.core.models import (
        Base,
        Topic,
        Account,
        Article,
        PublishJob,
        MetricsCollectionTask,
        Metrics,
    )
    from ai_ops.news import editorial

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine) as session, session.begin():
            yield session

    monkeypatch.setattr(db, "session_scope", scope)
    finished = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=2)
    with scope() as s:
        topic = Topic(name="科技")
        account = Account(platform="zhihu", nickname="编辑")
        s.add_all([topic, account])
        s.flush()
        article = Article(
            topic_id=topic.id,
            title="实验",
            content_type="long_article",
            extra={"_tech_news": {"edition": "zhihu", "style_version": "v1"}},
        )
        s.add(article)
        s.flush()
        jobs = [
            PublishJob(
                article_id=article.id,
                account_id=account.id,
                platform="zhihu",
                status="success",
                finished_at=finished,
            )
            for _ in range(2)
        ]
        s.add_all(jobs)
        s.flush()
        for idx, hours, views in [(0, 1, 3), (1, 24, 19)]:
            due_at = finished + timedelta(hours=hours)
            task = MetricsCollectionTask(
                job_id=jobs[0].id,
                interval_index=idx,
                window_seconds=hours * 3600,
                due_at=due_at,
                collection_deadline_at=due_at + timedelta(hours=1),
                status="succeeded",
                attempts=1,
                finished_at=due_at,
            )
            s.add(task)
            s.flush()
            s.add(
                Metrics(
                    job_id=jobs[0].id, collection_task_id=task.id, source="scheduled", views=views
                )
            )
    assert editorial.performance(1)["groups"] == []
    (group,) = editorial.performance(7)["groups"]
    assert (group["published"], group["observed"], group["views"]) == (2, 1, 19)


def test_draft_links_retry_without_rebuilding_or_changing_destination(tmp_path, monkeypatch):
    from ai_ops.news import orca, workflow

    chat = "cf1d3aac-7de0-4304-8c73-83a4fb0f612c"
    target = "orca_session_id:" + chat
    result = {
        "approval": {"route": "project_chat", "chat": chat, "code": "ABCDEF112233"},
        "drafts": {"wechat": 11, "xhs": 12, "zhihu": 13, "video": 14},
        "draft_notice": {"status": "pending", "request_id": "one-ready-request"},
    }
    attempts = []

    def send(*args, body):
        attempts.append(args)
        assert args[args.index("--to") + 1] == target
        assert args[args.index("--retry-request") + 1] == "one-ready-request"
        assert all(f"/articles/{i}" in body for i in range(11, 15))
        if len(attempts) == 1:
            raise orca.NoActiveSender("需要发件会话")
        if len(attempts) == 2:
            raise orca.OrcaUnavailable("回执不明")
        return {
            "message": {"id": "ready-msg", "subject": "草稿就绪 ABCDEF112233", "to_handle": target}
        }

    monkeypatch.setattr(orca, "call", send)
    path = tmp_path / "manifest.json"
    assert workflow.send_draft_notice(path, result, False)["draft_notice"]["status"] == "pending"
    assert (
        workflow.send_draft_notice(path, workflow.load(path), False)["draft_notice"]["status"]
        == "delivery_uncertain"
    )
    workflow.send_draft_notice(path, workflow.load(path), False)
    assert len(attempts) == 2
    assert (
        workflow.send_draft_notice(path, workflow.load(path), True)["draft_notice"]["message_id"]
        == "ready-msg"
    )
    workflow.send_draft_notice(path, workflow.load(path), True)
    assert len(attempts) == 3 and all(a == attempts[0] for a in attempts)


def test_native_bot_binding_keeps_writer_and_approval_in_origin(tmp_path, monkeypatch):
    from ai_ops.news import orca, workflow

    home = "cf1d3aac-7de0-4304-8c73-83a4fb0f612c"
    writer_home = "29ffed5f-a74b-4a2d-a709-a4c4b0612d37"
    bots = {"选题": ("lead", home), "主笔": ("writer", writer_home)}
    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    monkeypatch.setattr(orca, "destination", bots.__getitem__)
    monkeypatch.setattr(orca, "history", lambda chat: [])
    monkeypatch.setattr(orca, "current_chat", lambda: home)
    workflow.bind_chat("选题", "主笔")
    with pytest.raises(ValueError):
        workflow.bind_chat("选题", "选题")
    path = tmp_path / "proposal.json"
    proposal = {"status": "not_sent", "code": "123456ABCDEF"}
    workflow.check_proposal(path, proposal, here=True, retry_delivery=False)
    assert (proposal["route"], proposal["chat"], proposal["bot_id"]) == ("bot", home, "lead")
    assert proposal["writer_bot_id"] == "writer" and proposal["notify_drafts"]
    assert proposal["status"] == "awaiting_reply"
    group_offer = {"status": "not_sent", "code": "888888ABCDEF"}
    with monkeypatch.context() as group:
        group.setenv("ORCA_AGENT_SESSION_ID", "bot-group-member-example")
        group.setattr(orca, "deliver", lambda p: "group-to-home")
        workflow.check_proposal(path, group_offer, here=True, retry_delivery=False)
    assert group_offer["chat"] == home and group_offer["message_id"] == "group-to-home"
    monkeypatch.setattr(orca, "current_chat", lambda: writer_home)
    workflow.bind_chat()
    workflow.check_proposal(path, proposal, here=True, retry_delivery=False)
    assert workflow.load(path)["chat"] == home
    inline = {"status": "not_sent", "code": "112233ABCDEF"}
    workflow.check_proposal(path, inline, here=True, retry_delivery=False)
    assert inline["route"] == "current_chat" and inline["chat"] == writer_home


def test_new_cover_includes_source_figure_and_prefers_local_case(tmp_path, monkeypatch):
    from PIL import Image, ImageFont
    from ai_ops.news import media

    monkeypatch.setattr(media, "font", lambda size, bold=False: ImageFont.load_default(size=size))
    story = sources.from_feed("Source", ATOM, "https://example.org/feed")[0]
    # Each round adds a higher-priority picture and regenerates the cover, so the
    # preference order (case > source figure > page screenshot) is actually exercised.
    for name, color in [
        ("source.png", "#3060d0"),
        ("source-figure.png", "#e04020"),
        ("case.png", "#30b060"),
    ]:
        Image.new("RGB", (500, 320), color).save(tmp_path / name)
        (tmp_path / "cover.jpg").unlink(missing_ok=True)
        media.make_cover(tmp_path, story, "Verifying a new model")
        with Image.open(tmp_path / "cover.jpg") as cover:
            assert cover.size == media.COVER_SIZE
            assert media.COVER_SIZE[0] == media.COVER_SIZE[1], "公众号封面是 1:1 方图"
            expected = Image.new("RGB", cover.size, color)
            painted = sum(
                1
                for pixel, want in zip(cover.getdata(), expected.getdata())
                if max(abs(a - b) for a, b in zip(pixel, want)) < 4
            )
            assert painted > 2000, f"{name} should be painted onto the cover"
