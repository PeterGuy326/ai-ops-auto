import json
from datetime import UTC, datetime, timedelta

import pytest

from ai_ops.api import personal_editorial as editorial
from ai_ops.core.models import Article, Asset, Topic
from tests import test_ui_auth_security as admin_tests

ui_app = admin_tests.ui_app


class EditorDriver:
    async def complete(self, instruction, payload, **options):
        data = json.loads(payload)
        if "代表作" in data:
            assert len(data["代表作"]) == 3
            assert data["代表作"][2]["body"].endswith("归档全文结尾")
            result = {"rules": "用短句，开头提问，结尾回到现场。"}
        elif "段落" in data:
            assert "长文结尾" in data["段落"]["3"]
            result = {
                "changes": [{"paragraph": 3, "replacement": "长文结尾，仍是“原话”，共 21 天。"}]
            }
        else:
            result = {
                k: {**data["母稿"], "title": title}
                for k, title in (("zhihu", "知乎标题"), ("toutiao", "头条标题"))
            }
        return json.dumps(result, ensure_ascii=False)


@pytest.fixture
def workbench(ui_app, monkeypatch):
    client, factory = ui_app
    client.headers.update({"X-API-Key": "prod-ui-secret"})
    monkeypatch.setattr(editorial, "get_driver", EditorDriver)
    monkeypatch.setattr(editorial.settings, "openai_api_key", "fixture")
    with factory.begin() as db:
        topic = Topic(name="测试专题")
        db.add(topic)
        db.flush()
        master = Article(
            topic_id=topic.id,
            title="原稿",
            content_type="long_article",
            body=("测试原文。" * 240) + "\n\n不修改这一段。\r\n\r\n长文结尾，“原话”，21 天。",
        )
        archive = Article(
            topic_id=topic.id,
            title="历史作品",
            content_type="long_article",
            status="published",
            extra={"platform_archive": {"summary": "摘要"}},
        )
        db.add_all([master, archive])
        db.flush()
        db.add(
            Asset(
                article_id=master.id,
                local_path="cover.png",
                asset_type="image",
                source="user_upload",
            )
        )
        ids = master.id, archive.id
    return client, *ids


def test_local_voice_from_full_articles_without_model(workbench, monkeypatch):
    client, _, _ = workbench
    monkeypatch.setattr(editorial.settings, "llm_default", "openai")
    monkeypatch.setattr(editorial.settings, "openai_api_key", "")
    samples = [
        {"name": str(i), "body": f"为什么做实验？\n\n比如，第{i}次记录有区别。\n\n回到现场。"}
        for i in range(3)
    ]
    result = client.post("/news/writing-voices/analyze", json={"samples": samples}).json()
    assert (
        "3/3 篇从问题切入" in result["rules"]
        and "比如" in result["rules"]
        and "回到现场" in result["rules"]
    )


def test_full_editorial_workflow_and_version_conflicts(workbench):
    client, master, archive = workbench
    root = f"/articles/{master}"
    archived = client.get(f"/articles/{archive}").json()
    samples = [{"name": str(i), "body": f"测试代表作第{i}篇。"} for i in (1, 2)]
    corpus = {"samples": samples, "archive_ids": [archive]}
    voices = "/news/writing-voices"
    assert client.post(voices + "/analyze", json=corpus).status_code == 422
    body_url = f"/articles/{archive}/editorial/archive-body"
    assert (
        client.put(
            body_url, json={"updated_at": archived["updated_at"], "body": "摘要"}
        ).status_code
        == 422
    )
    assert client.put(
        body_url, json={"updated_at": archived["updated_at"], "body": "作者补录的归档全文结尾"}
    ).is_success
    learned = client.post(voices + "/analyze", json=corpus).json()
    assert "正文" not in str(learned["sources"])
    voice = {"name": "我的文风", **learned}
    first = client.post(voices, json=voice).json()["version"]
    assert client.post(voices, json=voice).json()["version"] == first
    second = client.post(voices, json={**voice, "rules": "从现场写起。"}).json()["version"]
    assert first != second and len(client.get(voices).json()) == 2

    original = client.get(root).json()
    url = root + "/editorial"
    rev = {"updated_at": original["updated_at"]}
    preview = client.post(url + "/polish", json={**rev, "voice": first}).json()
    changed = preview["proposal"]["body"]
    assert len(changed) > 1000 and "\r\n\r\n长文结尾，仍是" in changed
    assert preview["proposal"]["diff"] and client.get(root).json()["body"] == original["body"]
    human = changed + "\n\n作者最后补充。"
    edit = {"title": "人工定稿", "body": human}
    assert client.post(url + "/finalize", json={**edit, **rev}).status_code == 409
    final = client.post(
        url + "/finalize", json={**edit, "updated_at": preview["updated_at"]}
    ).json()
    snapshot = final["revisions"][final["final"]]
    assert snapshot["source"]["body"] == original["body"] and snapshot["voice"] == first
    editions = client.post(url + "/editions", json={"updated_at": final["updated_at"]}).json()
    ids = editions["editions"][final["final"]]
    assert (
        ids
        == client.post(url + "/editions", json={"updated_at": editions["updated_at"]}).json()[
            "editions"
        ][final["final"]]
    )
    zh = f"/articles/{ids['zhihu']}"
    tt = f"/articles/{ids['toutiao']}"
    state = client.get(zh + "/editorial").json()
    assert state["parent"] == {"id": master, "revision": final["final"], "voice": first}
    assert (
        client.put(
            zh + "/editorial/images", json={"asset_ids": [9999], "updated_at": state["updated_at"]}
        ).status_code
        == 422
    )
    assert client.put(
        zh + "/editorial/images", json={"asset_ids": [], "updated_at": state["updated_at"]}
    ).is_success
    variant = client.get(zh).json()
    assert client.patch(
        zh, json={**edit, "title": "独立标题", "updated_at": variant["updated_at"]}
    ).is_success
    assert not variant["assets"] and len(client.get(tt).json()["assets"]) == 1
    assert (
        client.get(tt).json()["title"] == "头条标题"
        and client.get(root).json()["title"] == "人工定稿"
    )


def test_numbers_quotes_links_and_repeated_paragraphs_fail_closed(workbench, monkeypatch):
    client, aid, _ = workbench
    root = f"/articles/{aid}"
    voice = client.post(
        "/news/writing-voices",
        json={
            "name": "测试",
            "rules": "短句",
            "sources": [
                {"file": str(i), "characters": i, "content_sha256": str(i) * 64} for i in (1, 2, 3)
            ],
        },
    ).json()
    for changes in (
        [{"paragraph": 3, "replacement": "删去了全部数字与引文。"}],
        [{"paragraph": 3, "replacement": "新表述“原话”，21 天。"}] * 2,
    ):

        async def generate(*args):
            return editorial.Changes(changes=changes)

        monkeypatch.setattr(editorial, "generate", generate)
        article = client.get(root).json()
        resp = client.post(
            root + "/editorial/polish",
            json={"updated_at": article["updated_at"], "voice": voice["version"]},
        )
        assert resp.status_code == 422
        assert "proposal" not in client.get(root + "/editorial").json()


def test_manual_observation_keeps_receipt_and_missing_metrics_separate(ui_app):
    from ai_ops.core.models import Account, PublishJob

    client, factory = ui_app
    client.headers.update({"X-API-Key": "prod-ui-secret"})
    with factory.begin() as db:
        topic = Topic(name="证据")
        db.add(topic)
        db.flush()
        article = Article(topic_id=topic.id, title="送审稿", content_type="long_article")
        account = Account(platform="toutiao", nickname="测试账号", topic_id=topic.id)
        db.add_all([article, account])
        db.flush()
        job = PublishJob(
            article_id=article.id,
            account_id=account.id,
            platform="toutiao",
            status="dead",
            raw_response={"outcome_uncertain": True},
            error="平台回执缺失",
        )
        db.add(job)
        db.flush()
        url = f"/jobs/{job.id}"
    before = client.get(url + "/evidence").json()
    assert before["outcome_uncertain"] and all(w["counts"] is None for w in before["windows"])
    note = {"evidence": "作品后台与定稿一致。", "visibility": "public"}
    assert client.post(url + "/observations", json=note).status_code == 422
    assert client.post(url + "/observations", json={**note, "post_id": "123"}).is_success
    report = client.get(url + "/evidence").json()
    assert report["visibility"] == "public" and report["post_id"] is None
    assert report["observations"][0]["post_id"] == "123"
    assert "reason" in client.get(url + "/comparison").json()


def test_comparison_uses_only_distinct_works_from_the_same_account_and_window(ui_app):
    from ai_ops.core.models import Account, Metrics, PublishJob
    from ai_ops.scheduler.metrics import ensure_metrics_collection_tasks

    client, factory = ui_app
    client.headers.update({"X-API-Key": "prod-ui-secret"})
    with factory.begin() as db:
        topic = Topic(name="同窗比较")
        db.add(topic)
        db.flush()
        accounts = [
            Account(nickname=n, platform="toutiao", topic_id=topic.id) for n in ("账号甲", "账号乙")
        ]
        db.add_all(accounts)
        db.flush()
        jobs = []
        for index, (account, views) in enumerate(
            ((accounts[0], 0), (accounts[1], 999), (accounts[0], 12))
        ):
            article = Article(topic_id=topic.id, title=f"作品{index}", content_type="long_article")
            db.add(article)
            db.flush()
            when = datetime(2026, 1, index + 1)
            job = PublishJob(
                article_id=article.id,
                account_id=account.id,
                platform="toutiao",
                status="success",
                platform_post_id=str(101 + index),
                finished_at=when,
            )
            db.add(job)
            db.flush()
            task = ensure_metrics_collection_tasks(db, job.id, anchor=when)[1]
            task.status, task.attempts, task.next_attempt_at, task.finished_at = (
                "succeeded",
                1,
                None,
                task.due_at,
            )
            db.flush()
            db.add(
                Metrics(job_id=job.id, collection_task_id=task.id, source="scheduled", views=views)
            )
            jobs.append(job.id)
    result = client.get(f"/jobs/{jobs[-1]}/comparison?seconds=86400").json()
    assert [r["views"] for r in result["entries"]] == [12, 0] and "作品2" in result["hypothesis"]
    assert "reason" in client.get(f"/jobs/{jobs[-1]}/comparison?seconds=3600").json()


def test_toutiao_exact_approval_is_replaced_and_cannot_self_approve(tmp_path, monkeypatch):
    from ai_ops.agent_contract.schemas import (
        ApprovalDecisionRequest,
        PlanPublicationRequest,
        RequestApprovalRequest,
        ScheduleRequest,
    )
    from ai_ops.agent_contract.service import AgentContractError, AgentControlPlane
    from ai_ops.config import settings
    from ai_ops.core.models import Account, ArticleEditorial
    from ai_ops.api.auth import Principal
    from ai_ops.publishers.registry import PublisherRegistry
    from ai_ops.publishers.toutiao import ToutiaoPublisher
    from ai_ops.core.enums import Platform
    from ai_ops.core.models import Base
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        topic = Topic(name="审批测试")
        db.add(topic)
        db.flush()
        acc = Account(nickname="本人测试账号", platform="toutiao", topic_id=topic.id, health="healthy")
        art = Article(
            topic_id=topic.id,
            title="头条标题",
            body="正文",
            content_type="long_article",
            target_platforms=["toutiao"],
        )
        db.add_all([acc, art])
        db.flush()
        db.add(
            ArticleEditorial(
                article_id=art.id, record={"parent": {"id": 100, "revision": "example"}}
            )
        )
        aid, dest = art.id, acc.id
    registry = PublisherRegistry()
    registry.register(Platform.TOUTIAO, ToutiaoPublisher)
    monkeypatch.setattr(settings, "toutiao_exact_publish_enabled", True)
    svc = AgentControlPlane(
        session_factory=factory, publisher_registry=registry, asset_vault_root=tmp_path
    )
    agent = Principal(
        "writer", "agent", frozenset({"plan:create", "approval:request", "schedule:create"})
    )
    human = Principal("owner", "human", frozenset({"approval:read", "approval:decide"}))
    at = datetime.now(UTC) + timedelta(hours=1)

    def plan(when, key):
        return svc.plan_publication(
            agent,
            PlanPublicationRequest(content_id=aid, account_ids=[dest], planned_for=when),
            idempotency_key=key,
        )

    with factory.begin() as db:
        other = Topic(name="第二个项目")
        db.add(other)
        db.flush()
        wrong = Account(nickname="另一个头条号", platform="toutiao", topic_id=other.id, health="healthy")
        db.add(wrong)
        db.flush()
        wrong_id = wrong.id
    with pytest.raises(AgentContractError) as mismatch:
        svc.plan_publication(agent, PlanPublicationRequest(content_id=aid, account_ids=[wrong_id], planned_for=at),
                             idempotency_key="wrong-project-0001")
    assert mismatch.value.code == "target_project_mismatch"
    old = plan(at, "first-plan-0001")
    approval = svc.request_approval(
        agent, RequestApprovalRequest(plan_id=old.plan_id), idempotency_key="approval-0001"
    )
    view = svc.get_approval(human, approval_id=approval.approval_id)
    assert view.content.body == "正文" and view.targets[0].account_id == dest
    decision = ApprovalDecisionRequest(expected_plan_digest=view.plan_digest, decision="approved")
    with pytest.raises(AgentContractError):
        svc.decide_approval(
            agent,
            approval_id=approval.approval_id,
            request=decision,
            idempotency_key="decision-0001",
        )
    svc.decide_approval(
        human, approval_id=approval.approval_id, request=decision, idempotency_key="decision-0002"
    )
    new = plan(at + timedelta(hours=1), "second-plan-0002")
    assert new.plan_digest != old.plan_digest
    with pytest.raises(AgentContractError):
        svc.schedule(
            agent, ScheduleRequest(plan_id=old.plan_id), idempotency_key="schedule-old-plan"
        )
    replacement = svc.request_approval(
        agent, RequestApprovalRequest(plan_id=new.plan_id), idempotency_key="approval-0002"
    )
    svc.decide_approval(
        human,
        approval_id=replacement.approval_id,
        request=ApprovalDecisionRequest(expected_plan_digest=new.plan_digest, decision="approved"),
        idempotency_key="decision-0003",
    )
    scheduled = svc.schedule(
        agent, ScheduleRequest(plan_id=new.plan_id), idempotency_key="schedule-new-plan"
    )
    replay = svc.schedule(agent, ScheduleRequest(plan_id=new.plan_id), idempotency_key="schedule-new-plan")
    assert replay.job_ids == scheduled.job_ids
    assert len(scheduled.job_ids) == 1
    engine.dispose()


def test_project_voice_claim_and_selected_editions(workbench):
    client, article_id, archive_id = workbench
    project_a = client.get(f"/articles/{article_id}").json()["topic_id"]
    project_b = client.post("/topics", json={"name": "另一个项目"}).json()["id"]
    base = "/news/writing-voices"
    voice = {"name": "短句", "rules": "原文", "sources": [
        {"file": str(i), "characters": 4, "content_sha256": str(i) * 64} for i in range(3)
    ]}
    assert client.post(base, json=voice).status_code == 422
    version = client.post(base, params={"topic_id": project_b}, json=voice).json()["version"]
    assert client.get(base, params={"topic_id": project_a}).json() == []
    url = f"/articles/{article_id}/editorial"
    original = client.get(f"/articles/{article_id}").json()
    stamp = {"updated_at": original["updated_at"]}
    assert client.post(url + "/polish", json={**stamp, "voice": version}).status_code == 404
    assert client.post(base + "/analyze", params={"topic_id": project_b},
                       json={"archive_ids": [archive_id]}).status_code == 422
    final = client.post(url + "/finalize", json={**stamp, "title": "手工定稿", "body": original["body"]}).json()
    assert final["revisions"][final["final"]]["source"]["title"] == original["title"]
    selected = client.post(url + "/editions", json={"updated_at": final["updated_at"], "platforms": ["wechat_mp"]}).json()
    variants = selected["editions"][final["final"]]
    assert set(variants) == {"wechat_mp"}
    more = client.post(url + "/editions", json={"updated_at": selected["updated_at"], "platforms":["toutiao"]}).json()
    assert more["editions"][final["final"]]["wechat_mp"] == variants["wechat_mp"]
    other = client.post("/accounts", json={"nickname":"异项目", "platform":"wechat_mp","topic_id":project_b}).json()
    edition = client.get("/articles/" + str(variants["wechat_mp"])).json()
    assert client.post(f"/articles/{edition['id']}/exports/{other['id']}", params={"version":edition["updated_at"]}).status_code == 409
    assert client.get(f"/topics/{project_b}/exports").json() == []


def test_claiming_legacy_records_preserves_ids(ui_app):
    from ai_ops.core.models import Account, WritingVoice

    client, factory = ui_app
    client.headers.update({"X-API-Key": "prod-ui-secret"})
    with factory.begin() as db:
        topic = Topic(name="认领项目")
        orphan = Account(platform="wechat_mp", nickname="原有公众号")
        voice = WritingVoice(version="a"*64, name="原有文风", rules="保留原文", sources=[])
        db.add_all([topic, orphan, voice])
        db.flush()
        project_id, account_id, version = topic.id, orphan.id, voice.version
    for kind, identity in [("accounts", account_id), ("voices", version)]:
        url = f"/topics/{project_id}/claim/{kind}/{identity}"
        assert client.post(url).is_success
        assert client.post(url).status_code == 409
    assert client.get("/topics/unassigned").json() == {"accounts": [], "voices": []}
    assert client.get(f"/accounts?topic_id={project_id}").json()[0]["id"] == account_id
    assert client.get(f"/news/writing-voices?topic_id={project_id}").json()[0]["version"] == version
