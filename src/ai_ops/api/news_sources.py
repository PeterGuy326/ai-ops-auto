"""Manage the subscription ledger used by the technology news desk and CLI."""

from contextlib import contextmanager
from uuid import UUID
import sqlite3
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool, StringConstraints
from sqlalchemy.orm import Session

from ..core.models import Article, Topic
from ..content.generator import ModelConfigurationError
from ..news import project_automation, project_drafts, project_news, project_selection, series, sources, workflow
from .auth import require_api_key
from .dependencies import get_session

router = APIRouter(prefix="/news", dependencies=[Depends(require_api_key)])
DB = Annotated[Session, Depends(get_session)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


def check_project(db, topic_id):
    if topic_id < 1 or db.get(Topic, topic_id) is None:
        raise HTTPException(404, "创作项目不存在")
    return topic_id


def source_directory(db, topic_id):
    return workflow.root() if topic_id is None else project_news.directory(check_project(db, topic_id))


@contextmanager
def subscription_errors():
    try:
        yield
    except (sources.FeedNotFound, project_news.CandidateMissing) as exc:
        raise HTTPException(404, str(exc)) from exc
    except (sources.FeedConflict, project_news.CandidateNotApproved, project_drafts.DraftConflict) as exc:
        raise HTTPException(409, str(exc)) from exc
    except (httpx.InvalidURL, UnicodeError) as exc:
        raise HTTPException(422, "请检查订阅地址和域名格式") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(422, f"订阅站点返回 HTTP {exc.response.status_code}") from exc
    except sources.FeedDNSUnavailable as exc:
        raise HTTPException(502, str(exc)) from exc
    except (httpx.RequestError, OSError) as exc:
        raise HTTPException(502, "无法连接订阅站点，请检查地址或稍后重试") from exc
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc):
            raise HTTPException(409, "订阅账本正在更新，请稍后重试") from exc
        raise


@router.post("/sources")
async def add_subscription(db: DB, name: str = Body(), url: str = Body(), topic_id: int | None = None):
    with subscription_errors():
        return await sources.subscribe(source_directory(db, topic_id), name, url, seed_defaults=topic_id is None)


@router.patch("/sources")
async def update_subscription(db: DB, name: str = Body(), enabled: StrictBool = Body(), topic_id: int | None = None):
    with subscription_errors():
        directory = source_directory(db, topic_id)
        if enabled:
            return await sources.resume_subscription(directory, name.strip(), seed_defaults=topic_id is None)
        return sources.pause_subscription(directory, name.strip(), seed_defaults=topic_id is None)


class Rules(BaseModel):
    criteria: str = Field(max_length=12000)
    keywords: list[Name] = Field(max_length=100)


class Binding(BaseModel):
    group: str = Field(max_length=256)
    roles: dict[Name, Name] = Field(max_length=30)
    recipient: str = Field(max_length=256)
    repository: str = Field(max_length=256)


class ManualCandidate(BaseModel):
    title: Name
    summary: str = Field(default="", max_length=16000)
    url: str = Field(default="", max_length=8192)


@router.put("/candidate-rules")
def save_candidate_rules(topic_id: int, data: Rules, db: DB):
    return project_news.save_setting(check_project(db, topic_id), "rules", {
        "criteria": data.criteria.strip(), "keywords": list(dict.fromkeys(data.keywords))})


@router.get("/legacy-subscriptions")
def preview_legacy(topic_id: int, db: DB):
    check_project(db, topic_id)
    return project_news.legacy_preview(topic_id)


@router.put("/legacy-project")
def bind_legacy_project(topic_id: int, db: DB):
    with subscription_errors():
        return workflow.bind_project(db, check_project(db, topic_id))


@router.post("/legacy-proposals/{code}/claim")
def claim_legacy_proposal(code: str, topic_id: int, db: DB):
    with subscription_errors():
        return workflow.claim_project(db, code, check_project(db, topic_id))


@router.post("/legacy-subscriptions/claim")
def claim_legacy(topic_id: int, db: DB):
    with subscription_errors():
        return project_news.claim_legacy(check_project(db, topic_id))


@router.get("/project-binding")
def project_binding_status(topic_id: int, db: DB):
    with subscription_errors(), project_news.ledger(check_project(db, topic_id)) as ledger:
        return {"enabled": project_news.collaboration_enabled(ledger, topic_id)}


@router.put("/project-binding")
def save_project_binding(topic_id: int, data: Binding, db: DB):
    with subscription_errors():
        return project_news.save_binding(check_project(db, topic_id), data.model_dump())


@router.post("/candidates")
def add_candidate(topic_id: int, data: ManualCandidate, db: DB):
    with subscription_errors():
        return project_news.add_manual(check_project(db, topic_id), data.title, data.summary.strip(), data.url.strip())


@router.get("/candidates/{candidate_id}")
def read_candidate(candidate_id: str, topic_id: int, db: DB):
    with subscription_errors():
        return project_news.candidate(check_project(db, topic_id), candidate_id)


@router.patch("/candidates/{candidate_id}")
def decide_candidate(candidate_id: str, topic_id: int, db: DB,
                     status: Literal["approved", "skipped", "pending"] = Body(embed=True),
                     request_draft: StrictBool = Body(default=False)):
    with subscription_errors():
        check_project(db, topic_id)
        item = project_news.candidate(topic_id, candidate_id)
        if status == "approved" and series.matches_published(item, series.published_keys(db, topic_id)):
            raise project_drafts.DraftConflict("本项目已发布同题作品")
        if request_draft:
            view = project_news.snapshot(topic_id, db)
            candidate = next((row for row in view["candidates"] if row["id"] == candidate_id), None)
            if not candidate or not candidate["offered_at"] or not (candidate["selection"] or {}).get("eligible"):
                raise project_news.CandidateNotApproved("当前选题未通过本轮路线筛选")
        return project_news.decide(topic_id, candidate_id, status, request_draft=request_draft)


class Policy(BaseModel):
    mode: Literal["guided", "pinned", "autonomous"]
    candidate_id: str | None = Field(default=None, max_length=160)
    automation_id: UUID | None = None


@router.put("/project-policy")
def save_policy(topic_id: int, data: Policy, db: DB):
    with subscription_errors():
        check_project(db, topic_id)
        if data.mode == "pinned":
            if not data.candidate_id:
                raise ValueError("请从选题池选一个作者指定的题")
            item = project_news.candidate(topic_id, data.candidate_id)
            if series.matches_published(item, series.published_keys(db, topic_id)):
                raise project_drafts.DraftConflict("本项目已发布同题作品")
        else:
            data.candidate_id = None
        return project_news.save_setting(topic_id, "policy", data.model_dump(mode="json"))


@router.get("/automation")
def automation(topic_id: int, db: DB):
    with subscription_errors(), project_news.ledger(check_project(db, topic_id)) as ledger:
        policy = project_news.setting(ledger, "policy")
        poll = project_news.setting(ledger, "poll")
        run = project_news.setting(ledger, "run")
    return {**project_automation.orca_status(policy["automation_id"]), "poll": poll, "run": run}


@router.post("/candidates/{candidate_id}/quick-draft")
async def quick_draft(candidate_id: str, topic_id: int, db: DB):
    check_project(db, topic_id)
    with subscription_errors():
        try:
            return {"article_id": await project_drafts.quick_draft(db, topic_id, candidate_id)}
        except (project_news.CandidateMissing, project_news.CandidateNotApproved, project_drafts.DraftConflict):
            raise
        except ModelConfigurationError as exc:
            raise HTTPException(503, str(exc)) from exc
        except Exception:
            raise HTTPException(502, "模型出稿失败，请检查项目的模型配置") from None


@router.get("/series")
def project_series(topic_id: int, db: DB):
    with subscription_errors():
        return series.stats(db, check_project(db, topic_id))


@router.put("/series/{article_id}")
def tag_article(article_id: int, topic_id: int, db: DB,
                tags: Annotated[list[project_selection.SeriesId], Field(max_length=5)] = Body(embed=True)):
    check_project(db, topic_id)
    article = db.get(Article, article_id, with_for_update=True)
    if article is None or article.topic_id != topic_id:
        raise HTTPException(404, "当前项目没有这篇稿件")
    tags = list(dict.fromkeys(tags))
    article.extra = {**(article.extra or {}), "series": tags}
    db.flush()
    return {"tags": tags}
