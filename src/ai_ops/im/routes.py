import hmac
from datetime import datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints

from ..api.auth import require_api_key
from ..api.personal_editorial import DB, draft, project, record, save_record
from ..content.manager import create_article
from ..core.models import Article, ArticleEditorial
from ..core.schemas import ArticleIn
from . import selection, store

router = APIRouter(dependencies=[Depends(require_api_key)], tags=["im"])


@router.post("/im/inbound")
def inbound(message: store.Inbound, background_tasks: BackgroundTasks):
    result = store.receive(message)
    if result["action"] == "forward":
        for entry_id in result["ids"]:
            background_tasks.add_task(store.capture, entry_id)
    return result


@router.get("/references")
def references(
    action: Literal["forward", "note"] | None = None,
    limit: int = Query(20, ge=1, le=100),
    before: int | None = Query(None, ge=1),
    tag: str | None = Query(None, min_length=1, max_length=64),
):
    return store.list_entries(action, limit, before, tag)


class ReferenceLink(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=65536)]


@router.post("/references")
def add_reference(body: ReferenceLink, background_tasks: BackgroundTasks):
    if store.links(body.url) != [body.url]:
        raise HTTPException(422, "请输入一条完整的 HTTP(S) 链接")
    return inbound(store.Inbound(channel="workbench", message_id=str(uuid4()), text=body.url), background_tasks)


class Tags(BaseModel):
    tags: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    ] = Field(max_length=32)


@router.patch("/references/{entry_id}/tags")
def update_tags(entry_id: int, body: Tags):
    if not store.set_tags(entry_id, body.tags):
        raise HTTPException(404, "参考条目不存在")
    return {"tags": list(dict.fromkeys(body.tags))}


@router.delete("/references/{entry_id}")
def remove(entry_id: int):
    if not store.remove(entry_id):
        raise HTTPException(404, "参考条目不存在")
    return {"removed": True}


class DraftWithReferences(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
    body: str = Field(min_length=1)
    reference_ids: selection.ReferenceIds
    reference_receipt: selection.ReferenceReceipt


@router.post("/topics/{topic_id}/reference-drafts", status_code=201)
def save_reference_draft(topic_id: int, data: DraftWithReferences, db: DB):
    project(db, topic_id)
    if not data.body.strip() or not data.reference_ids:
        raise HTTPException(422, "请输入正文并选择参考")
    refs = selection.resolve(data.reference_ids, require_snapshot=True)
    if not hmac.compare_digest(selection.preview_receipt(topic_id, refs), data.reference_receipt):
        raise HTTPException(409, "参考或所属项目已变更，请重新生成草稿")
    created = create_article(db, ArticleIn(
        topic_id=topic_id, title=data.title, body=data.body, content_type="long_article",
    ))
    article = db.get(Article, created.id)
    db.add(ArticleEditorial(article_id=article.id, record=selection.with_association({}, article, refs, "input")))
    return {"id": article.id, "topic_id": topic_id}


class SelectReferences(BaseModel):
    updated_at: datetime
    reference_ids: selection.ReferenceIds


def scoped_article(db, topic_id: int, article_id: int) -> Article:
    article = db.get(Article, article_id)
    if article is None or article.topic_id != topic_id:
        raise HTTPException(404, "当前项目没有这篇稿件")
    return article


@router.get("/topics/{topic_id}/articles/{article_id}/references")
def manuscript_references(topic_id: int, article_id: int, db: DB):
    article = scoped_article(db, topic_id, article_id)
    version = selection.manuscript_version(article)
    history = record(db, article.id).get("reference_versions", {})
    return {"current": version, "versions": list(history.values())}


@router.put("/topics/{topic_id}/articles/{article_id}/references")
def select_manuscript_references(topic_id: int, article_id: int, data: SelectReferences, db: DB):
    scoped_article(db, topic_id, article_id)
    article = draft(db, article_id, data.updated_at)
    refs = selection.resolve(data.reference_ids)
    state = record(db, article.id)
    updated = selection.with_association(state, article, refs, "selection")
    if state != updated:
        save_record(db, article, data.updated_at, updated)
    return manuscript_references(topic_id, article_id, db)
