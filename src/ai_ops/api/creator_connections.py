"""Create and revoke personal authoring connections in the authenticated workbench."""

from datetime import UTC, datetime, timedelta
import hashlib
import secrets
import os
from pathlib import Path
import sysconfig
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..agent_contract.digest import canonical_sha256
from ..core.models import AgentOperation, Article, ArticleEditorial, CreatorConnection, Topic
from .auth import require_api_key
from .dependencies import get_session
from .remote_creator import MCP_PATH


def authenticated_admin(key: str = Depends(require_api_key)):
    if not settings.api_key:
        raise HTTPException(403, "请先配置工作台管理密钥，再管理 Agent 连接")


router = APIRouter(
    prefix="/topics/{topic_id}/agent-connections", dependencies=[Depends(authenticated_admin)]
)
DB = Annotated[Session, Depends(get_session)]


class NewConnection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    permissions: list[Literal["read", "create", "revise", "model", "remote"]] = Field(min_length=1, max_length=5)


def view(row):
    return {
        "id": row.id,
        "topic_id": row.topic_id,
        "name": row.name,
        "permissions": row.permissions,
        "revoked": row.revoked_at is not None,
    }


@router.get("")
def list_connections(topic_id: int, db: DB):
    return [
        view(row)
        for row in db.scalars(
            select(CreatorConnection)
            .where(CreatorConnection.topic_id == topic_id)
            .order_by(CreatorConnection.id.desc())
        )
    ]


@router.get("/pilot")
def pilot(topic_id: int, db: DB):
    if db.get(Topic, topic_id) is None:
        raise HTTPException(404, "项目不存在")
    grants = list(db.scalars(select(CreatorConnection).where(CreatorConnection.topic_id == topic_id)))
    first_use = {f"creator/{g.id}": g.first_connected_at for g in grants}
    writes = {principal: [] for principal in first_use}
    saves = {"stage_content", "generate_draft"}
    proposals = {"propose_revision", "optimize_draft"}
    draft_count = 0
    drafting_connections = set()
    model_calls = 0
    suggestions = set()
    article_ids = set()
    for principal, operation, key, finished, article_id in db.execute(
        select(AgentOperation.principal_id, AgentOperation.operation, AgentOperation.idempotency_key,
               AgentOperation.updated_at, AgentOperation.response_json["article_id"].as_integer())
        .where(AgentOperation.principal_id.in_(first_use), AgentOperation.response_status_code.between(200, 299),
               AgentOperation.operation.in_(saves | proposals))
    ):
        writes[principal].append(finished)
        if first_use[principal] is None or finished < first_use[principal]:
            first_use[principal] = finished
        if operation in saves:
            draft_count += 1
            drafting_connections.add(principal)
        else:
            suggestions.add(canonical_sha256([principal, operation, key]))
            article_ids.add(article_id)
        if operation in {"generate_draft", "optimize_draft"}:
            model_calls += 1

    adopted = set()
    if article_ids:
        revisions = db.scalars(
            select(ArticleEditorial.record["revisions"]).join(Article, Article.id == ArticleEditorial.article_id)
            .where(Article.topic_id == topic_id, Article.id.in_(article_ids))
        )
        for versions in revisions:
            for revision in (versions or {}).values():
                adopted.update(suggestions.intersection(revision.get("accepted_creator_proposals", [])))
    now = datetime.now(UTC).replace(tzinfo=None)
    mature = {p: first for p, first in first_use.items() if first and first <= now - timedelta(days=7)}
    returned = 0
    for principal, first in mature.items():
        stamps = writes[principal]
        if len(stamps) >= 2:
            next_day = min(stamps) + timedelta(days=1)
            returned += any(next_day <= stamp <= first + timedelta(days=7) for stamp in stamps)
    return {
        "remote_url": settings.creator_mcp_public_origin + MCP_PATH if settings.creator_mcp_public_origin else None,
        "connections": len(grants), "connected": sum(first is not None for first in first_use.values()),
        "drafting_connections": len(drafting_connections),
        "drafts": draft_count, "suggestions": len(suggestions), "adopted": len(adopted),
        "model_writes": model_calls, "mature_connections": len(mature), "returned_within_week": returned,
    }


@router.post("", status_code=201)
def create_connection(topic_id: int, data: NewConnection, db: DB, response: Response):
    if db.get(Topic, topic_id) is None:
        raise HTTPException(404, "项目不存在")
    if "revise" in data.permissions and "read" not in data.permissions:
        raise HTTPException(422, "提修改建议需要同时授权读稿")
    granted = set(data.permissions)
    if not granted.intersection({"read", "create", "revise"}):
        raise HTTPException(422, "请至少授权一项创作操作")
    if "model" in granted and not granted.intersection({"create", "revise"}):
        raise HTTPException(422, "调用工作台模型需要授权新建草稿或提修改建议")
    if "remote" in granted and not settings.creator_mcp_public_origin:
        raise HTTPException(422, "此工作台尚未配置远程 MCP 地址")
    token = "aoc_" + secrets.token_urlsafe(32)
    row = CreatorConnection(
        topic_id=topic_id,
        name=data.name,
        permissions=sorted(set(data.permissions)),
        token_sha256=hashlib.sha256(token.encode("ascii")).hexdigest(),
    )
    db.add(row)
    db.flush()
    executable = "ai-ops-mcp.exe" if os.name == "nt" else "ai-ops-mcp"
    response.headers["Cache-Control"] = "no-store"
    return {
        **view(row),
        "token": token,
        "command": str(Path(sysconfig.get_path("scripts")) / executable),
        "remote_url": settings.creator_mcp_public_origin + MCP_PATH if "remote" in granted else None,
    }


@router.delete("/{connection_id}")
def revoke_connection(topic_id: int, connection_id: int, db: DB):
    row = db.scalar(
        select(CreatorConnection).where(
            CreatorConnection.id == connection_id, CreatorConnection.topic_id == topic_id
        )
    )
    if row is None:
        raise HTTPException(404, "连接不存在")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC).replace(tzinfo=None)
    return view(row)
