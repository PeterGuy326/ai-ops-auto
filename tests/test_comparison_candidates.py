from datetime import datetime

from ai_ops.core.models import Account, Article, Metrics, PublishJob, Topic
from ai_ops.news import project_news
from ai_ops.scheduler.metrics import ensure_metrics_collection_tasks
from tests import test_ui_auth_security as admin_tests

ui_app = admin_tests.ui_app


def test_select_pair_and_save_hypothesis_once_in_its_own_pool(ui_app, monkeypatch, tmp_path):
    client, factory = ui_app
    client.headers["X-API-Key"] = "prod-ui-secret"
    monkeypatch.setattr(project_news.workflow, "root", lambda: tmp_path / "tech-news")
    with factory.begin() as db:
        a, b = Topic(name="本项目"), Topic(name="其他")
        db.add_all([a, b])
        db.flush()
        account = Account(nickname="本账号", platform="toutiao", topic_id=a.id)
        db.add(account)
        db.flush()
        ids = []
        for i, topic in enumerate([a, a, a, b]):
            art = Article(topic_id=topic.id, title=f"作品 {i}", content_type="long_article")
            db.add(art)
            db.flush()
            when = datetime(2026, 1, 1 + i)
            job = PublishJob(
                account_id=account.id,
                platform="toutiao",
                article_id=art.id,
                status="success",
                platform_post_id=f"work-{i}",
                publisher_kind="测试采集器",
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
            db.add(
                Metrics(
                    collection_task_id=task.id,
                    job_id=job.id,
                    source="scheduled",
                    views=i,
                    likes=i,
                    collected_at=task.due_at,
                )
            )
            ids.append(job.id)
        topics = a.id, b.id
    url = f"/jobs/{ids[0]}/comparison"
    report = client.get(url, params={"reference": ids[1]}).json()
    assert report["topic_id"] == topics[0] and {r["job"] for r in report["options"]} == set(
        ids[1:3]
    )
    assert [r["views"] for r in report["entries"]] == [0, 1]
    assert all(
        r["source"] == "scheduled" and r["collected_at"] and r["metric_id"]
        for r in report["entries"]
    )
    assert "reason" in client.get(url, params={"reference": ids[3]}).json()
    assert "reason" in client.get(url, params={"reference": ids[0]}).json()
    assert "reason" in client.get(url, params={"seconds": 3600}).json()
    payload = dict(seconds=86400, reference=ids[1], digest=report["digest"])
    assert client.post(url + "/candidate", json={**payload, "digest": "0" * 64}).status_code == 409
    assert not project_news.snapshot(topics[0])["candidates"]
    saved = client.post(url + "/candidate", json=payload).json()
    assert saved["status"] == "pending" and saved["source"] == "作品复盘"
    assert (
        "work-0" in saved["summary"] and "work-1" in saved["summary"] and "采集" in saved["summary"]
    )
    project_news.decide(topics[0], saved["id"], "approved")
    assert client.post(url + "/candidate", json=payload).json()["status"] == "approved"
    reverse = f"/jobs/{ids[1]}/comparison"
    reverse_report = client.get(reverse, params={"reference": ids[0]}).json()
    assert (
        client.post(
            reverse + "/candidate",
            json={"seconds": 86400, "reference": ids[0], "digest": reverse_report["digest"]},
        ).json()["id"]
        == saved["id"]
    )
    assert len(project_news.snapshot(topics[0])["candidates"]) == 1
    assert not project_news.snapshot(topics[1])["candidates"]
