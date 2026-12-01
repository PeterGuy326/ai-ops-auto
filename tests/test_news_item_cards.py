"""Actual owner-comment receipts from the installed Orca item store in a disposable DB."""

import json
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ai_ops.core.models import Article, Base, Topic
from ai_ops.news import editorial, item_cards, orca, style, workflow
from ai_ops.news.sources import Story

CASES = json.loads((Path(__file__).parent / "fixtures/news/orca-item-answers.json").read_text())


def proposal(case):
    item = case["detail"]["item"]
    story = Story("source", "原生回执验证", case["url"], "2026-11-28T00:00:00+00:00", "")
    return {
        "code": case["code"],
        "chat": item["chat"]["id"],
        "route": "bot",
        "bot_id": item["owner"]["botId"],
        "bot": "科技选题",
        "status": "awaiting_reply",
        "style": style.GENERIC,
        "story": asdict(story),
        "case_url": None,
        "card": {"number": item["number"], "uid": item["uid"]},
    }


@pytest.mark.parametrize("case", CASES, ids=["consent", "decline"])
@pytest.mark.parametrize("github_target", [None, "editor/editor.github.io"])
async def test_review_native_item_decision(case, github_target, tmp_path, monkeypatch):
    p = proposal(case)
    detail = deepcopy(case["detail"])
    if github_target:
        p["github_target"] = github_target
        ask = next(e["data"]["ask"] for e in detail["events"] if "ask" in e["data"])
        ask["context"] = orca.notice(p)
        ask["questions"][0]["prompt"] = item_cards.question(p["code"], github_target)

    def show(*args):
        assert args == ("bot", "item", "show", str(p["card"]["number"]))
        return detail

    monkeypatch.setattr(orca, "call", show)
    monkeypatch.setattr(orca, "history", lambda chat: [])
    # Long-form editions now carry the source screenshot, and the download endpoint only
    # serves assets under settings.data_dir — so keep the package root inside it, as in
    # production (data_dir/outputs/tech-news/<package>).
    from ai_ops.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(workflow, "root", lambda: tmp_path / "outputs" / "tech-news")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine) as s, s.begin():
            yield s

    monkeypatch.setattr(workflow, "session_scope", scope)
    with scope() as session:
        topic = Topic(name="原生选题卡测试项目")
        session.add(topic)
        session.flush()
        p["topic_id"] = topic.id
    monkeypatch.setattr(workflow, "require_database_at_head", lambda: None)
    directory = workflow.package_dir(Story(**p["story"]), p["style"], None)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "proposal.json"
    workflow.save(path, p)
    calls = []

    async def capture(story, directory, case_url):
        (directory / "source.png").touch()
        return {"evidence": "isolated test source"}

    async def write(*args):
        calls.append("draft")
        copy = editorial.ArticleCopy(title="隔离测试", body="正文")
        card = editorial.Card(heading="隔离", text="测试", narration="旁白")
        return editorial.Editions(wechat=copy, zhihu=copy, xhs=copy.model_dump(), cards=[card] * 3)

    monkeypatch.setattr(workflow.media, "capture", capture)

    async def github(article, story, evidence, case):
        assert article.title == "隔离测试" and evidence == "isolated test source"
        calls.append("github")
        return editorial.ArticleCopy(title="技术手记", body="## 验证方法\n\n测试")

    monkeypatch.setattr(editorial, "write_github", github)
    monkeypatch.setattr(editorial, "write_editions", write)
    monkeypatch.setattr(editorial, "performance", lambda *, topic_id: {})
    monkeypatch.setattr(workflow.media, "cards", lambda *args: [])
    monkeypatch.setattr(workflow.media, "render_video", lambda *args: 10)
    first = await workflow.review(p["code"])
    assert first == await workflow.review(p["code"])
    saved = workflow.load(path)
    evidence = saved["approval_evidence"]
    assert evidence["question_event"] == saved["card"]["question_event"]
    assert evidence["answer_event"] != evidence["question_event"]
    with scope() as session:
        articles = session.scalars(select(Article.status)).all()
    if evidence["user_reply"] == "同意":
        assert saved["status"] == "approved" and calls == (
            ["draft", "github"] if github_target else ["draft"]
        )
        assert len(articles) == (5 if github_target else 4) and all(
            status == "draft" for status in articles
        )
        assert len(first["drafts"]) == len(articles) and first["approval"]["evidence"] == evidence
        if github_target:
            from ai_ops.api.main import download_article

            assert first["approval"]["github_target"] == github_target
            assert "验证方法" in (directory / "github.md").read_text()
            with scope() as session:
                a = session.get(Article, first["drafts"]["github"])
                assert a.target_platforms == ["github_pages"]
                assert a.extra["_tech_news"]["github_target"] == github_target
                response = download_article(a.id, session)
                with ZipFile(
                    BytesIO(b"".join([part async for part in response.body_iterator]))
                ) as bundle:
                    assert (
                        bundle.read("article.md").decode().startswith("# 技术手记\n\n## 验证方法")
                    )
                await response.background()
    else:
        assert evidence["user_reply"] == "不同意" and first["status"] == "skipped"
        assert articles == [] and not calls and not (directory / "story.json").exists()


def test_item_creation_recovers_add_and_set_receipts(monkeypatch):
    case = CASES[0]
    p = proposal(case)
    p.pop("card")
    detail = deepcopy(case["detail"])
    events = detail["events"]
    item = detail["item"]
    state = {"created": False, "asked": False}
    writes = []

    def call(*args):
        command = args[2]
        if command == "list":
            return {"items": [item] if state["created"] else []}
        if command == "show":
            current = events[:3] if state["asked"] else events[:1]
            return {
                "item": {
                    **item,
                    "status": "needs_you" if state["asked"] else "planned",
                    "lastEventId": current[-1]["id"],
                },
                "events": current,
            }
        if command == "add":
            writes.append(command)
            assert "--link" in args and case["url"] in args
            state["created"] = True
        if command == "set":
            writes.append(command)
            assert args[-6:] == (
                "--ask",
                item_cards.question(p["code"]),
                "--option",
                "同意",
                "--option",
                "不同意",
            )
            assert "--expected-version" in args and "--recommended" not in args
            state["asked"] = True
        raise orca.OrcaUnavailable("模拟原生写入成功后回执中断")

    monkeypatch.setattr(orca, "call", call)
    monkeypatch.setattr(orca, "current_chat", lambda: p["chat"])
    for _ in range(2):
        with pytest.raises(orca.OrcaUnavailable, match="中断"):
            item_cards.ensure(p, lambda: None)
    item_cards.ensure(p, lambda: None)
    item_cards.ensure(p, lambda: None)
    assert p["card"]["question_event"] == events[1]["id"] and writes == ["add", "set"]


def test_only_owner_answering_bound_question_counts(monkeypatch):
    case = CASES[0]
    p = proposal(case)
    detail = deepcopy(case["detail"])
    monkeypatch.setattr(orca, "call", lambda *args: detail)
    answer = detail["events"][-2]
    for actor, data in [
        ({"kind": "bot"}, {"text": "同意", "answers": "e2", "actsFor": {"kind": "owner"}}),
        ({"kind": "owner"}, {"text": "同意", "answers": "e999"}),
        ({"kind": "owner"}, {"text": "同意", "plain": True}),
        ({"kind": "owner"}, {"text": "例如：同意", "answers": "e2"}),
        ({"kind": "owner"}, {"text": "默认同意", "answers": "e2"}),
        ({"kind": "owner"}, {"text": "同意吗？", "answers": "e2"}),
        ({"kind": "owner"}, {"text": "跳过其他题，同意这个", "answers": "e2"}),
    ]:
        answer.update(actor=actor, data=data)
        assert orca.decision(p, entries=[]) is None
    answer.update(actor={"kind": "owner"}, data={"text": "这个题先不写", "answers": "e2"})
    assert orca.decision(p, entries=[]) == "skipped"
    detail["item"]["chat"]["id"] = "elsewhere"
    with pytest.raises(orca.OrcaUnavailable):
        orca.decision(p, entries=[])


def test_free_reply_requires_clear_reference_and_owner_intent():
    p = proposal(CASES[0])
    p.pop("card")
    notice = orca.notice(p)

    def read(text, offer=notice):
        return orca.decision(
            p,
            entries=[
                {"kind": "message", "role": "assistant", "text": offer},
                {"kind": "message", "role": "user", "text": text},
            ],
        )

    assert read("这个题我同意出草稿。") == "approved"
    assert read("我同意这个选题，写吧。") == "approved"
    assert read("这条先不写。") == "skipped"
    assert read("别写这条了。") == "skipped"
    assert read(p["code"] + "，可以写", offer="无上下文") == "approved"
    for text in (
        "如果同意就写",
        "我说的是另一个题",
        "默认选择同意",
        "继续",
        "同意但是先别写",
        "助手说同意",
    ):
        assert read(text) is None
    assert read("同意", offer="示例：" + notice) is None
    assert read("同意", offer=notice + "\n另一个选题 123456ABCDEF") is None


async def test_offer_in_bot_home_creates_card_and_finished_offer_stays_closed(
    tmp_path, monkeypatch
):
    home = "20000000-0000-0000-0000-000000000001"
    monkeypatch.setenv("ORCA_AGENT_SESSION_ID", home)
    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    monkeypatch.setattr(orca, "current_chat", lambda: home)
    monkeypatch.setattr(orca, "history", lambda chat: [])
    workflow.save(
        tmp_path / "notification.json",
        {"route": "bot", "chat": home, "bot_id": "lead", "bot": "科技选题"},
    )
    workflow.save(
        tmp_path / "team.json", {"topic_id": 99, "lead_home": home, "lead_bot_id": "lead"}
    )
    (tmp_path / "github").mkdir()
    workflow.save(
        tmp_path / "github/account.json", {"topic_id": 99, "draft_target": "old/old.github.io"}
    )
    opened = []

    def ensure(p, persist):
        opened.append(p["code"])
        p["card"] = {"number": 33, "uid": "isolated-item", "question_event": "e7"}
        persist()

    monkeypatch.setattr(item_cards, "ensure", ensure)
    story = Story("source", "演示", "https://example.org/new", "2026-11-28T00:00:00+00:00", "")
    result = await workflow.produce(story, style.GENERIC, offer_only=True, here=True)
    assert result["status"] == "awaiting_reply" and result["card"]["number"] == 33
    assert "old/old.github.io" in result["notice"]
    package = workflow.package_dir(story, style.GENERIC, None)
    workflow.save(
        tmp_path / "github/account.json", {"topic_id": 99, "draft_target": "new/new.github.io"}
    )
    assert workflow.load(package / "proposal.json")["github_target"] == "old/old.github.io"
    workflow.save(package / "manifest.json", {"drafts": {"wechat": 9}})
    assert (await workflow.produce(story, style.GENERIC, offer_only=True, here=True))["drafts"] == {
        "wechat": 9
    }
    workflow.card(result["code"])
    assert opened == [result["code"]]
