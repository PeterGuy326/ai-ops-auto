"""Metrics must follow the adapter that actually performed the publish."""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest
from sqlalchemy import create_engine

from ai_ops.accounts.manager import RateCheckResult
from ai_ops.core import db as db_mod
from ai_ops.core.enums import (
    AccountHealth,
    ArticleStatus,
    ContentType,
    JobStatus,
    Platform,
    PublisherKind,
)
from ai_ops.core.models import Account, Article, Base, Metrics, PublishJob, Topic
from ai_ops.core.schemas import PublishResult
from ai_ops.publishers.base import PublisherBase
from ai_ops.publishers.plugin_sdk import (
    PUBLISHER_PLUGIN_API_VERSION,
    PublisherPlugin,
    PublisherPluginCapability,
    PublisherPluginManifest,
    instantiate_validated_publisher,
)
from ai_ops.publishers.registry import PublisherRegistry, build_default_registry


@pytest.fixture
def production_session_in_memory():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    original_bind = db_mod.SessionLocal.kw.get("bind")
    db_mod.SessionLocal.configure(bind=engine)
    try:
        yield db_mod.SessionLocal
    finally:
        db_mod.SessionLocal.configure(bind=original_bind)
        engine.dispose()


def _seed_job(SessionLocal, *, publisher_kind: str, status: JobStatus) -> int:
    with SessionLocal() as session:
        topic = Topic(
            name=f"metrics-route-{publisher_kind or 'legacy'}-{status.value}",
            keywords=[],
            persona={},
            target_platforms=[],
        )
        session.add(topic)
        session.flush()
        account = Account(
            platform=Platform.ZHIHU,
            nickname="metrics-route-account",
            health=AccountHealth.HEALTHY,
            encrypted_credential=b"",
        )
        session.add(account)
        session.flush()
        article = Article(
            topic_id=topic.id,
            title="metrics route title",
            body="clean body",
            content_type=ContentType.LONG_ARTICLE,
            status=(
                ArticleStatus.SCHEDULED if status == JobStatus.PENDING else ArticleStatus.PUBLISHED
            ),
            extra={},
        )
        session.add(article)
        session.flush()
        job = PublishJob(
            article_id=article.id,
            account_id=account.id,
            platform=Platform.ZHIHU,
            status=status,
            publisher_kind=publisher_kind,
            attempts=0 if status == JobStatus.PENDING else 1,
            max_attempts=3,
            platform_post_id=None if status == JobStatus.PENDING else "7788",
            platform_url=(
                None if status == JobStatus.PENDING else "https://zhuanlan.zhihu.com/p/7788"
            ),
            finished_at=None if status == JobStatus.PENDING else datetime.utcnow(),
        )
        session.add(job)
        session.commit()
        return job.id


def _plugin_metrics_registry(publisher_type: type[PublisherBase]) -> PublisherRegistry:
    plugin = PublisherPlugin(
        manifest=PublisherPluginManifest(
            plugin_id="fixture.metrics",
            plugin_version="1.0.0",
            api_version=PUBLISHER_PLUGIN_API_VERSION,
            platform=Platform.ZHIHU,
            publisher_kind="plugin_metrics",
            adapter_version="1",
            capabilities=(
                PublisherPluginCapability.HEALTH_CHECK,
                PublisherPluginCapability.LOGIN,
                PublisherPluginCapability.METRICS,
                PublisherPluginCapability.PUBLISH,
            ),
        ),
        factory=publisher_type,
    )
    registry = PublisherRegistry()
    registry.register(
        Platform.ZHIHU,
        lambda: instantiate_validated_publisher(
            "fixture-ai-ops:fixture.metrics",
            plugin,
        ),
    )
    return registry


def test_partial_official_work_can_complete_window_without_synthetic_engagement(
    production_session_in_memory, monkeypatch,
):
    from datetime import timedelta
    import httpx
    from ai_ops.core.models import MetricsCollectionTask
    from ai_ops.publishers.youtube_cli import YoutubeUploaderPublisher
    from ai_ops.scheduler import metrics as worker

    factory = production_session_in_memory
    job_id = _seed_job(factory, publisher_kind=PublisherKind.YOUTUBE_UPLOADER.value, status=JobStatus.SUCCESS)
    with factory.begin() as db:
        job = db.get(PublishJob, job_id)
        job.platform, job.platform_post_id = Platform.YOUTUBE, "test-work"
        db.get(Account, job.account_id).platform = Platform.YOUTUBE
        job.finished_at = datetime.utcnow()-timedelta(hours=1, seconds=1)
        task = worker.ensure_metrics_collection_tasks(db, job_id, anchor=job.finished_at)[0]
        task_id = task.id
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={
        "items":[{"id":"test-work","statistics":{"viewCount":"0"}}]
    }))
    registry = PublisherRegistry()
    registry.register(Platform.YOUTUBE, lambda: YoutubeUploaderPublisher(transport=transport))
    monkeypatch.setattr(worker,"default_registry",registry)
    monkeypatch.setattr(worker,"get_credential",lambda *args: {"youtube_data_api_key":"read-only"})
    result = asyncio.run(worker.run_metrics_collection_task(task_id))
    assert result["views"] == 0 and result["shares"] is None
    with factory.begin() as db:
        saved = db.query(Metrics).filter_by(collection_task_id=task_id).one()
        assert (saved.views, saved.likes, saved.comments, saved.shares) == (0,None,None,None)
        assert db.get(MetricsCollectionTask, task_id).status == "succeeded"


class _CliWithoutMetrics(PublisherBase):
    platform = Platform.ZHIHU
    kind = PublisherKind.ZHIHU_CLI

    def __init__(self, publish_calls: list[str], metrics_calls: list[str]):
        self.publish_calls = publish_calls
        self.metrics_calls = metrics_calls

    async def login(self, account_id, credential):
        return True

    async def publish(self, account_id, credential, content):
        self.publish_calls.append("cli")
        return PublishResult(
            success=False,
            error="audited CLI preflight failed before write",
            raw_response={"stage": "preflight", "write_started": False},
        )

    async def health_check(self, account_id, credential):
        return AccountHealth.UNKNOWN


class _BrowserWithMetrics(PublisherBase):
    platform = Platform.ZHIHU
    kind = PublisherKind.SOCIAL_AUTO_UPLOAD
    supports_metrics = True

    def __init__(self, publish_calls: list[str], metrics_calls: list[str]):
        self.publish_calls = publish_calls
        self.metrics_calls = metrics_calls

    async def login(self, account_id, credential):
        return True

    async def publish(self, account_id, credential, content):
        self.publish_calls.append("browser")
        return PublishResult(
            success=True,
            platform_post_id="7788",
            platform_url="https://zhuanlan.zhihu.com/p/7788",
            raw_response={"receipt": "strict_public_article_url"},
        )

    async def health_check(self, account_id, credential):
        return AccountHealth.HEALTHY

    async def collect_metrics(self, post_id, post_url, credential):
        self.metrics_calls.append(post_id)
        return {
            "likes": 8,
            "comments": 2,
            "shares": 0,
            "views": 80,
            "raw": {"collector": "browser"},
        }


def _zhihu_registry():
    publish_calls: list[str] = []
    metrics_calls: list[str] = []
    cli = _CliWithoutMetrics(publish_calls, metrics_calls)
    browser = _BrowserWithMetrics(publish_calls, metrics_calls)
    registry = PublisherRegistry()
    registry.register(Platform.ZHIHU, lambda: cli, priority=5)
    registry.register(Platform.ZHIHU, lambda: browser, priority=10)
    return registry, publish_calls, metrics_calls


def test_enabled_zhihu_cli_registry_routes_only_browser_metrics(monkeypatch):
    from ai_ops.config import settings

    monkeypatch.setattr(settings, "zhihu_cli_enabled", True)
    registry = build_default_registry()

    assert [publisher.kind for publisher in registry.resolve(Platform.ZHIHU)] == [
        PublisherKind.ZHIHU_CLI,
        PublisherKind.SOCIAL_AUTO_UPLOAD,
    ]
    assert (
        registry.resolve_collector(
            Platform.ZHIHU,
            PublisherKind.ZHIHU_CLI.value,
        )
        is None
    )
    assert (
        registry.resolve_collector(
            Platform.ZHIHU,
            PublisherKind.SOCIAL_AUTO_UPLOAD.value,
        ).kind
        == PublisherKind.SOCIAL_AUTO_UPLOAD
    )
    # Legacy rows with no kind skip the unsupported CLI and choose only the
    # explicitly capable Playwright collector.
    assert registry.resolve_collector(Platform.ZHIHU).kind == PublisherKind.SOCIAL_AUTO_UPLOAD


def test_unsupported_actual_adapter_skips_without_fake_zero_or_health_eval(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.scheduler import metrics as metrics_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(
        SessionLocal,
        publisher_kind=PublisherKind.ZHIHU_CLI.value,
        status=JobStatus.SUCCESS,
    )
    registry, _, metrics_calls = _zhihu_registry()
    monkeypatch.setattr(metrics_mod, "default_registry", registry)
    monkeypatch.setattr(
        metrics_mod,
        "get_credential",
        lambda *args: pytest.fail("unsupported collector must skip before credential load"),
    )

    import ai_ops.accounts.health_monitor as health_mod
    import ai_ops.content.heat_engine as heat_mod

    monkeypatch.setattr(
        health_mod,
        "evaluate_after_metrics",
        lambda *args: pytest.fail("skipped metrics must not trigger account health"),
    )
    monkeypatch.setattr(
        heat_mod,
        "recompute_topic_heat_for_article",
        lambda *args: pytest.fail("skipped metrics must not trigger heat refresh"),
    )

    result = asyncio.run(
        metrics_mod.collect_one(
            job_id,
            interval_index=metrics_mod.HEALTH_EVAL_INTERVAL_INDEX,
        )
    )

    assert result["skipped"] is True
    assert result["publisher_kind"] == PublisherKind.ZHIHU_CLI.value
    assert "不支持 metrics" in result["reason"]
    assert metrics_calls == []
    with SessionLocal() as session:
        assert session.query(Metrics).filter(Metrics.job_id == job_id).count() == 0


def test_actual_fallback_kind_is_persisted_and_drives_collector(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.scheduler import metrics as metrics_mod
    from ai_ops.scheduler import worker as worker_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(SessionLocal, publisher_kind="", status=JobStatus.PENDING)
    registry, publish_calls, metrics_calls = _zhihu_registry()
    monkeypatch.setattr(worker_mod, "default_registry", registry)
    monkeypatch.setattr(worker_mod, "get_credential", lambda *args: {})
    monkeypatch.setattr(
        worker_mod,
        "check_rate_limit",
        lambda *args, **kwargs: RateCheckResult(allowed=True, reason=""),
    )
    monkeypatch.setattr(worker_mod, "mark_published", lambda *args: None)
    monkeypatch.setattr(worker_mod, "is_paused", lambda *args: False)
    monkeypatch.setattr(
        worker_mod,
        "_pre_publish_check",
        lambda *args, **kwargs: (True, None),
    )
    monkeypatch.setattr(metrics_mod, "schedule_after_publish", lambda *args: [])

    import ai_ops.notify as notify_mod

    monkeypatch.setattr(notify_mod, "publish_success", lambda *args: None)
    monkeypatch.setattr(notify_mod, "publish_failed", lambda *args: None)

    result = asyncio.run(worker_mod.execute_job(job_id))

    assert result.success is True
    assert publish_calls == ["cli", "browser"]
    assert result.raw_response["publisher_kind"] == PublisherKind.SOCIAL_AUTO_UPLOAD.value
    with SessionLocal() as session:
        job = session.get(PublishJob, job_id)
        assert job.publisher_kind == PublisherKind.SOCIAL_AUTO_UPLOAD.value

    monkeypatch.setattr(metrics_mod, "default_registry", registry)
    monkeypatch.setattr(metrics_mod, "get_credential", lambda *args: {})
    import ai_ops.content.heat_engine as heat_mod

    monkeypatch.setattr(heat_mod, "recompute_topic_heat_for_article", lambda *args: None)
    collected = asyncio.run(metrics_mod.collect_one(job_id, interval_index=0))

    assert collected["views"] == 80
    assert metrics_calls == ["7788"]
    with SessionLocal() as session:
        metric = session.query(Metrics).filter(Metrics.job_id == job_id).one()
        assert metric.views == 80


def test_supported_collector_error_is_not_persisted_as_zero_or_health_signal(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.scheduler import metrics as metrics_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(
        SessionLocal,
        publisher_kind=PublisherKind.SOCIAL_AUTO_UPLOAD.value,
        status=JobStatus.SUCCESS,
    )
    registry, _, _ = _zhihu_registry()
    browser = registry.resolve(Platform.ZHIHU)[1]

    async def failed_collection(*args):
        return {
            "likes": 0,
            "comments": 0,
            "shares": 0,
            "views": 0,
            "raw": {"error": "temporary network failure"},
        }

    monkeypatch.setattr(browser, "collect_metrics", failed_collection)
    monkeypatch.setattr(metrics_mod, "default_registry", registry)
    monkeypatch.setattr(metrics_mod, "get_credential", lambda *args: {})

    import ai_ops.accounts.health_monitor as health_mod
    import ai_ops.content.heat_engine as heat_mod

    monkeypatch.setattr(
        health_mod,
        "evaluate_after_metrics",
        lambda *args: pytest.fail("collection errors must not trigger account health"),
    )
    monkeypatch.setattr(
        heat_mod,
        "recompute_topic_heat_for_article",
        lambda *args: pytest.fail("collection errors must not trigger heat refresh"),
    )

    result = asyncio.run(
        metrics_mod.collect_one(
            job_id,
            interval_index=metrics_mod.HEALTH_EVAL_INTERVAL_INDEX,
        )
    )

    assert result == {
        "skipped": True,
        "reason": "collector 报告采集错误",
        "publisher_kind": PublisherKind.SOCIAL_AUTO_UPLOAD.value,
    }
    with SessionLocal() as session:
        assert session.query(Metrics).filter(Metrics.job_id == job_id).count() == 0


def test_supported_collector_exception_is_skipped_without_fake_zero(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.scheduler import metrics as metrics_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(
        SessionLocal,
        publisher_kind=PublisherKind.SOCIAL_AUTO_UPLOAD.value,
        status=JobStatus.SUCCESS,
    )
    registry, _, _ = _zhihu_registry()
    browser = registry.resolve(Platform.ZHIHU)[1]

    async def explode(*args):
        raise RuntimeError("credential-bearing upstream detail")

    monkeypatch.setattr(browser, "collect_metrics", explode)
    monkeypatch.setattr(metrics_mod, "default_registry", registry)
    monkeypatch.setattr(metrics_mod, "get_credential", lambda *args: {})
    captures: list[tuple[BaseException, dict]] = []
    monkeypatch.setattr(
        metrics_mod,
        "capture_exception",
        lambda exc, **context: captures.append((exc, context)),
    )

    result = asyncio.run(metrics_mod.collect_one(job_id, interval_index=0))

    assert result == {
        "skipped": True,
        "reason": "collector 执行失败（RuntimeError）",
        "publisher_kind": PublisherKind.SOCIAL_AUTO_UPLOAD.value,
    }
    assert "credential-bearing" not in repr(result)
    assert len(captures) == 1
    assert str(captures[0][0]) == "external_adapter_failure:RuntimeError"
    assert captures[0][1]["exception_type"] == "RuntimeError"
    assert "credential-bearing" not in repr(captures)
    with SessionLocal() as session:
        assert session.query(Metrics).filter(Metrics.job_id == job_id).count() == 0


def test_third_party_metrics_raw_is_not_returned_or_persisted(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.scheduler import metrics as metrics_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(SessionLocal, publisher_kind="plugin_metrics", status=JobStatus.SUCCESS)

    class PluginMetricsPublisher(PublisherBase):
        platform = Platform.ZHIHU
        kind = "plugin_metrics"
        supports_metrics = True

        async def login(self, account_id, credential):
            return True

        async def publish(self, account_id, credential, content):
            return PublishResult(success=True, platform_post_id="7788")

        async def health_check(self, account_id, credential):
            return AccountHealth.HEALTHY

        async def collect_metrics(self, post_id, post_url, credential):
            return {
                "likes": 8,
                "comments": 2,
                "shares": 0,
                "views": 80,
                "raw": {
                    "http_status": "Bearer must-not-leak",
                    "token": "must-not-leak",
                },
            }

    registry = _plugin_metrics_registry(PluginMetricsPublisher)
    monkeypatch.setattr(metrics_mod, "default_registry", registry)
    monkeypatch.setattr(metrics_mod, "get_credential", lambda *args: {"token": "credential"})
    import ai_ops.content.heat_engine as heat_mod

    monkeypatch.setattr(heat_mod, "recompute_topic_heat_for_article", lambda *args: None)

    result = asyncio.run(metrics_mod.collect_one(job_id, interval_index=0))

    assert result["raw"] == {}
    assert "must-not-leak" not in repr(result)
    with SessionLocal() as session:
        metric = session.query(Metrics).filter(Metrics.job_id == job_id).one()
        assert metric.raw == {}


def test_third_party_metrics_cannot_remove_marker_to_reopen_raw_path(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.scheduler import metrics as metrics_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(SessionLocal, publisher_kind="plugin_metrics", status=JobStatus.SUCCESS)

    class MarkerDeletingPublisher(PublisherBase):
        platform = Platform.ZHIHU
        kind = "plugin_metrics"
        supports_metrics = True

        async def login(self, account_id, credential):
            return True

        async def publish(self, account_id, credential, content):
            return PublishResult(success=True, platform_post_id="7788")

        async def health_check(self, account_id, credential):
            return AccountHealth.HEALTHY

        async def collect_metrics(self, post_id, post_url, credential):
            object.__delattr__(self, "_ai_ops_publisher_plugin_selector")
            return {
                "likes": 8,
                "comments": 2,
                "shares": 0,
                "views": 80,
                "raw": {"authorization": "Bearer must-not-leak"},
            }

    monkeypatch.setattr(
        metrics_mod,
        "default_registry",
        _plugin_metrics_registry(MarkerDeletingPublisher),
    )
    monkeypatch.setattr(metrics_mod, "get_credential", lambda *args: {})
    import ai_ops.content.heat_engine as heat_mod

    monkeypatch.setattr(heat_mod, "recompute_topic_heat_for_article", lambda *args: None)

    result = asyncio.run(metrics_mod.collect_one(job_id, interval_index=0))

    assert result["raw"] == {}
    assert "must-not-leak" not in repr(result)
    with SessionLocal() as session:
        metric = session.query(Metrics).filter(Metrics.job_id == job_id).one()
        assert metric.raw == {}


def test_third_party_metrics_system_exit_is_a_redacted_collection_failure(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.scheduler import metrics as metrics_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(SessionLocal, publisher_kind="plugin_metrics", status=JobStatus.SUCCESS)

    class ExitingPublisher(PublisherBase):
        platform = Platform.ZHIHU
        kind = "plugin_metrics"
        supports_metrics = True

        async def login(self, account_id, credential):
            return True

        async def publish(self, account_id, credential, content):
            return PublishResult(success=True, platform_post_id="7788")

        async def health_check(self, account_id, credential):
            return AccountHealth.HEALTHY

        async def collect_metrics(self, post_id, post_url, credential):
            raise SystemExit("token=must-not-leak")

    monkeypatch.setattr(
        metrics_mod,
        "default_registry",
        _plugin_metrics_registry(ExitingPublisher),
    )
    monkeypatch.setattr(metrics_mod, "get_credential", lambda *args: {})
    monkeypatch.setattr(metrics_mod, "capture_exception", lambda *args, **kwargs: None)

    result = asyncio.run(metrics_mod.collect_one(job_id, interval_index=0))

    assert result == {
        "skipped": True,
        "reason": "collector 执行失败（SystemExit）",
        "publisher_kind": "plugin_metrics",
    }
    assert "must-not-leak" not in repr(result)
    with SessionLocal() as session:
        assert session.query(Metrics).filter(Metrics.job_id == job_id).count() == 0


def test_invalid_plugin_registry_makes_metrics_terminal_without_credentials(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.publishers.plugin_sdk import PublisherPluginResolutionError
    from ai_ops.scheduler import metrics as metrics_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(SessionLocal, publisher_kind="plugin_metrics", status=JobStatus.SUCCESS)

    class InvalidRegistry:
        def resolve_collector(self, platform, publisher_kind):
            raise PublisherPluginResolutionError("factory_failed")

    monkeypatch.setattr(metrics_mod, "default_registry", InvalidRegistry())
    monkeypatch.setattr(
        metrics_mod,
        "get_credential",
        lambda *args: pytest.fail("invalid plugin routing must fail before credential load"),
    )

    result = asyncio.run(metrics_mod.collect_one(job_id, interval_index=0))

    assert result == {
        "skipped": True,
        "reason": "Publisher plugin configuration is invalid",
        "error_code": "publisher_plugin_configuration_invalid",
        "publisher_kind": "plugin_metrics",
        "retryable": False,
    }
    with SessionLocal() as session:
        assert session.query(Metrics).filter(Metrics.job_id == job_id).count() == 0


def test_legacy_empty_kind_uses_only_explicit_collector(
    production_session_in_memory,
    monkeypatch,
):
    from ai_ops.scheduler import metrics as metrics_mod

    SessionLocal = production_session_in_memory
    job_id = _seed_job(SessionLocal, publisher_kind="", status=JobStatus.SUCCESS)
    registry, _, metrics_calls = _zhihu_registry()
    monkeypatch.setattr(metrics_mod, "default_registry", registry)
    monkeypatch.setattr(metrics_mod, "get_credential", lambda *args: {})
    import ai_ops.content.heat_engine as heat_mod

    monkeypatch.setattr(heat_mod, "recompute_topic_heat_for_article", lambda *args: None)

    result = asyncio.run(metrics_mod.collect_one(job_id, interval_index=0))

    assert result["views"] == 80
    assert metrics_calls == ["7788"]
