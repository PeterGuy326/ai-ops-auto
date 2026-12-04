from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from ai_ops.api import project_writing, story_angles
from ai_ops.core.models import (
    Account, ApprovalRequest, Article, ArticleEditorial, CandidateAnglePlan, PublicationPlan, PublishJob, Topic, WritingVoice,
)
from ai_ops.news import project_news
from tests.test_ui_auth_security import ui_app as ui_app


@pytest.fixture
def author(ui_app, monkeypatch, tmp_path):
    client, sessions = ui_app
    client.headers["X-API-Key"] = "prod-ui-secret"
    monkeypatch.setattr(project_news.workflow, "root", lambda: tmp_path / "tech-news")
    return client, sessions


def test_work_queue_tracks_current_copy_pending_approvals_and_unconfirmed_receipts(author):
    c, sessions = author
    now = datetime.now(UTC).replace(tzinfo=None)
    with sessions.begin() as db:
        a, b = Topic(name="本项目"), Topic(name="别的项目")
        db.add_all([a,b])
        db.flush()
        def article(topic, title):
            art = Article(topic_id=topic.id, title=title, body="正文", content_type="long_article")
            db.add(art)
            db.flush()
            return art
        master, saved, changed, suggested, edition = [article(a, title) for title in
            ("待定母稿", "已有定稿", "定稿后改过", "有新建议", "已拆平台稿")]
        foreign = article(b, "另一项目同名稿")
        for art in (saved,changed,suggested):
            state = {"final":"v", "revisions":{"v":{"title":art.title, "body":"先前正文" if art == changed else art.body}}}
            if art == suggested:
                state["proposal"] = {"body":"润色建议"}
            db.add(ArticleEditorial(article_id=art.id, record=state))
        db.add(ArticleEditorial(article_id=edition.id, record={"parent":{"id":master.id}}))
        for i, (art, expiry) in enumerate(((edition,None),(edition,now-timedelta(days=1)),(foreign,None))):
            plan = PublicationPlan(article_id=art.id, state="approval_pending", content_digest="0"*64,
                                   plan_digest=str(i)*64, content_snapshot={}, targets=[], planned_for=now,
                                   created_by="operator", created_by_type="agent")
            db.add(plan)
            db.flush()
            db.add(ApprovalRequest(plan_id=plan.id, plan_digest=plan.plan_digest, status="pending",
                                   requested_by="operator", requested_by_type="agent", expires_at=expiry))
        account=Account(topic_id=a.id,nickname="账号",platform="zhihu")
        db.add(account)
        db.flush()
        job=PublishJob(account_id=account.id, article_id=edition.id, platform="zhihu", status="dead",
                       raw_response={"outcome_uncertain":True})
        db.add(job)
        db.flush()
        topic, job_id = a.id, job.id
    queue = c.get(f"/topics/{topic}/work-queue").json()
    assert {r["title"] for r in queue["manuscripts"]} == {"待定母稿","定稿后改过","有新建议"}
    assert [r["title"] for r in queue["approvals"]] == ["已拆平台稿"]
    assert [r["id"] for r in queue["receipts"]] == [job_id]
    c.post(f"/jobs/{job_id}/observations",json={"visibility":"rejected","evidence":"创作中心显示拒绝"}).raise_for_status()
    assert c.get(f"/topics/{topic}/work-queue").json()["receipts"] == []


def test_preview_applies_unsaved_rules_without_persisting_or_crossing_projects(author, monkeypatch):
    c, sessions = author
    a = c.post("/topics",json={"name":"预览项目"}).json()["id"]
    b = c.post("/topics",json={"name":"另一个项目"}).json()["id"]
    with sessions.begin() as db:
        for topic,version in ((a,"a"*64),(b,"b"*64)):
            db.add(WritingVoice(topic_id=topic, version=version, name="文风", rules="从问题写起", sources=[]))
    url = f"/topics/{a}/writing-settings"
    c.put(url,json={"revision":0,"settings":{"audience":"已保存读者"}}).raise_for_status()
    before = c.get(url).json()
    data = {"sample":"货架有 12 本书。","settings":{"audience":"待保存读者","default_voice":"a"*64}}
    assert c.post(url+"/preview",json={**data,"settings":{"default_voice":"b"*64}}).status_code == 422
    reply = "有多少本？货架上有 12 本书。"
    async def generate(schema,instruction,payload):
        assert payload["写作设置"]["audience"]=="待保存读者" and payload["文风规则"]=="从问题写起"
        return schema(body=reply,explanation="用问题带出数量")
    monkeypatch.setattr(project_writing,"generate",generate)
    assert c.post(url+"/preview",json=data).json()["body"]==reply
    reply="货架上有 20 本书。"
    assert c.post(url+"/preview",json=data).status_code==422
    assert c.get(url).json()==before
    with sessions() as db:
        assert db.scalar(select(func.count(Article.id)))==0


def test_first_draft_creates_project_only_when_needed(author):
    c, sessions = author
    text = "自己的原稿\n" * 500 + "最后一句。"
    assert c.post("/articles/first-draft", json={"title": "空", "body": "   "}).status_code == 422
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Topic)) == 0
    response = c.post("/articles/first-draft", json={"title": " 第一篇 ", "body": text})
    assert response.status_code == 200, response.text
    draft = response.json()
    assert draft["body"] == text and draft["title"] == "第一篇"
    assert c.get("/topics").json()[0]["name"] == "我的创作"
    assert c.get(f'/articles/{draft["id"]}').json()["topic_id"] == draft["topic_id"]
    c.post("/topics", json={"name": "第二个项目"}).raise_for_status()
    assert c.post("/articles/first-draft", json={"title": "无明确归属", "body": text}).status_code == 409


def test_templates_copy_selected_settings_and_voice_rules_only(author):
    c, sessions = author
    a = c.post("/topics", json={"name": "原项目"}).json()["id"]
    b = c.post("/topics", json={"name": "其他项目"}).json()["id"]
    with sessions.begin() as db:
        for topic, key in ((a, "a"), (b, "b")):
            db.add(WritingVoice(topic_id=topic, name="同名文风", version=key*64,
                                rules="先说原料，再说做法。", sources=[{"file": "私有文件.md"}]))
    settings = {"audience": "家里做饭的人", "columns": ["食材", "做法", "食材"], "instructions": "按顺序写。",
                "roles": "编辑复核份量", "default_voice": "a"*64}
    path = f"/topics/{a}/writing-settings"
    assert c.put(path, json={"revision": 0, "settings": {**settings, "default_voice": "b"*64}}).status_code == 422
    assert c.put(path, json={"revision": 0, "settings": settings}).json()["settings"]["columns"] == ["食材", "做法"]
    assert c.put(path, json={"revision": 0, "settings": settings}).status_code == 409
    templates = f"/topics/{a}/writing-templates"
    selection = {"name": "做法模板", "fields": ["columns", "roles", "voice"], "revision": 1}
    assert c.post(templates, json={**selection, "fields": ["sources"]}).status_code == 422
    saved = c.post(templates, json=selection).json()
    assert set(saved["settings"]) == {"columns", "roles", "voice"}
    assert set(saved["settings"]["voice"]) == {"name", "rules"}
    c.put(path, json={"revision": 1, "settings": {**settings, "roles": "编辑已换岗"}}).raise_for_status()
    assert c.post(templates, json=selection).status_code == 409
    assert c.get("/topics/writing-templates").json() == [saved]
    create = f'/topics/writing-templates/{saved["id"]}/projects'
    dest = c.post(create, json={"name": "复制的新项目"}).json()["id"]
    assert c.post(create, json={"name": "复制的新项目"}).status_code == 409
    form = c.get(f"/topics/{dest}/writing-settings").json()["settings"]
    assert form["columns"] == ["食材", "做法"] and form["roles"] == settings["roles"]
    assert form["audience"] == form["instructions"] == "" and form["default_voice"] != "a"*64
    with sessions() as db:
        voice = db.get(WritingVoice, form["default_voice"])
        assert voice.topic_id == dest and voice.sources == []
        assert db.scalar(select(func.count(Article.id)).where(Article.topic_id == dest)) == 0


def test_project_review_uses_scoped_rules_and_expires_after_changes(author, monkeypatch):
    c, _ = author
    article = c.post("/articles/first-draft", json={"title": "怎样做鱼", "body": "这里写了食材和份量。"}).json()
    a, article_id = article["topic_id"], article["id"]
    b = c.post("/topics", json={"name": "商业观察", "persona": {"audience": "商业读者"}}).json()["id"]
    c.post("/articles", json={"topic_id": b, "title": "别处的稿子", "body":"跨项目标记", "content_type":"long_article"}).raise_for_status()
    path = f"/topics/{a}/writing-review"
    settings = {"audience": "家庭读者", "columns": ["食材"]}
    assert c.post(f"/topics/{b}/writing-review/{article_id}", json={"updated_at":article["updated_at"]}).status_code == 404
    assert c.get(path).json()["configured"] is False
    c.put(f"/topics/{a}/writing-settings", json={"revision":0, "settings":settings}).raise_for_status()

    async def verdict(schema, instruction, data):
        assert data["设置"]["audience"] == "家庭读者" and data["正文"] == article["body"]
        return schema(conforms=True, column="食材", reason="列出了份量。", suggestion="")

    monkeypatch.setattr(project_writing, "generate", verdict)
    assert c.post(path + f"/{article_id}", json={"updated_at":article["updated_at"]}).json()["conforms"]
    assert [r["id"] for r in c.get(path).json()["items"]] == [article_id]
    assert not c.get(path).json()["items"][0]["stale"]
    c.put(f"/topics/{a}/writing-settings", json={"revision":1, "settings":{"instructions":"核对做法"}}).raise_for_status()
    assert c.get(path).json()["items"][0]["stale"]


def test_final_and_platform_editions_keep_the_selected_voice_and_rule_snapshot(author, monkeypatch):
    c, sessions = author
    original = c.post("/articles/first-draft", json={"title":"母稿", "body":"正文最后一句保留。"}).json()
    a = original["topic_id"]
    path = f'/articles/{original["id"]}/editorial'
    with sessions.begin() as db:
        for k in ("a", "b"):
            db.add(WritingVoice(topic_id=a, name=k, version=k*64, rules=k+"的规则", sources=[]))
    settings = f"/topics/{a}/writing-settings"
    c.put(settings, json={"revision":0, "settings":{"instructions":"项目旧规则", "default_voice":"a"*64}}).raise_for_status()
    final = c.post(path+"/finalize", json={"title":original["title"], "body":original["body"],
                  "updated_at":original["updated_at"], "voice":"b"*64}).json()
    saved = final["revisions"][final["final"]]
    assert saved["voice"] == "b"*64 and saved["writing_settings"]["default_voice"] == "a"*64
    c.put(settings, json={"revision":1, "settings":{"instructions":"项目新规则", "default_voice":"b"*64}}).raise_for_status()

    async def platform_copy(schema, instruction, payload):
        assert payload["文风"] == "b的规则" and payload["项目写作要求"]["instructions"] == "项目旧规则"
        return schema(zhihu={"title":original["title"], "body":original["body"]})

    monkeypatch.setattr("ai_ops.api.personal_editorial.generate", platform_copy)
    result = c.post(path+"/editions", json={"updated_at":final["updated_at"], "platforms":["zhihu"]})
    assert result.status_code == 200, result.text
    edition = result.json()["editions"][final["final"]]["zhihu"]
    parent = c.get(f"/articles/{edition}/editorial").json()["parent"]
    assert parent == {"id":original["id"], "revision":final["final"], "voice":"b"*64}


def test_approved_angles_require_real_project_sources_and_save_one_full_draft(author, monkeypatch):
    c, sessions = author
    old = c.post("/articles/first-draft", json={"title":"旧稿示例", "body":"只在项目 A 可见的旧稿。"}).json()
    a = old["topic_id"]
    b = c.post("/topics", json={"name":"另一项目"}).json()["id"]
    other = c.post("/articles", json={"topic_id": b, "title":"旧稿示例", "body":"其他项目的例证", "content_type":"long_article"}).json()
    item = project_news.add_manual(a, "家庭烹饪", "编辑选题依据", "https://example.org/recipe")
    base = f'/news/candidates/{item["id"]}/angles'
    path = base + f"?topic_id={a}"
    draft = base + f"/draft?topic_id={a}"
    assert c.post(path).status_code == 409
    assert c.get(base + f"?topic_id={b}").status_code == 404
    project_news.decide(a, item["id"], "approved")
    used_ref = other["id"]
    body = "根据来源整理的完整段落。\n" * 200 + "最后一句。"

    async def generate(schema, instruction, payload):
        if schema == story_angles.Pitches:
            assert [r["id"] for r in payload["可参考旧稿"]] == [old["id"]]
            return schema(options=[
                {"question":"先准备哪些食材？","opening":"食材要先备好。","article_ids":[used_ref],"missing":["待采访作者"]},
                {"question":"如何安排时间？","opening":"从出锅倒推。","article_ids":[],"missing":[]},
            ])
        assert payload["切入点"]["opening"] == "修改后的开头。"
        return schema(title="厨房准备", body=body)

    monkeypatch.setattr(story_angles, "generate", generate)
    assert c.post(path).status_code == 422
    used_ref = old["id"]
    plan = c.post(path).json()
    assert plan["options"][0]["references"][0]["id"] == old["id"]
    assert plan["options"][1]["references"] == []
    choose = {"index":0, "revision":plan["revision"], "question":"选哪些食材？","opening":"修改后的开头。"}
    c.put(f"/topics/{a}/writing-settings", json={"revision":0, "settings":{"audience":"家常菜作者"}}).raise_for_status()
    assert c.get(path).json()["options"] == [] and c.post(draft, json=choose).status_code == 409
    choose["revision"] = c.post(path).json()["revision"]
    article_id = c.post(draft, json=choose).json()["article_id"]
    assert c.post(draft, json=choose).json()["article_id"] == article_id
    with sessions.begin() as db:
        saved = db.get(CandidateAnglePlan, (a, item["id"]))
        saved.plan = {**saved.plan, "source": {key: value for key, value in saved.plan["source"].items() if key != "series"}}
    assert c.post(draft, json=choose).json()["article_id"] == article_id
    assert c.post(draft, json={**choose, "index":1}).status_code == 409
    created = c.get(f"/articles/{article_id}").json()
    assert created["topic_id"] == a and created["body"].startswith(choose["opening"])
    assert body in created["body"] and "待采访作者" in created["body"] and item["url"] in created["body"]
    assert created["extra"]["candidate_angle"]["reference_ids"] == [old["id"]]
    with sessions() as db:
        assert db.scalar(select(func.count(Article.id)).where(Article.topic_id == a)) == 2
