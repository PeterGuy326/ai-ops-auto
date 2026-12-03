"""IM control plane, with scoped bearer access and the existing protected admin browser."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from ..config import settings
from ..personal_im.base import AssistantEvent, SendRequest
from ..personal_im.inbound import archive_assistant
from ..personal_im.mobile import MobileShare, archive_share
from ..personal_im.router import SendConflict, options, send
from ..personal_im.store import Store
from ..profile.collect.snapshots import collect as collect_snapshots
from .auth import _bearer_scheme, authenticate, require_api_key
from .dependencies import get_session

router = APIRouter(tags=["personal-im"])


def personal_admin(scope):
    def authorized(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
        db: Session = Depends(get_session),
    ) -> str:
        if getattr(request.state, "admin_browser", False):
            if not settings.api_key:
                raise HTTPException(401, "个人画像需要配置管理密钥")
            require_api_key(request, None)
            return "workbench-owner"
        principal = authenticate(credentials, db)
        if principal.type != "human" or not principal.has_scope(scope):
            raise HTTPException(403, "该身份没有所需的个人 IM 权限")
        return principal.principal_id

    return authorized


def personal_store() -> Store:
    return Store(settings.data_dir)


@router.post("/im/send")
def send_message(
    body: SendRequest,
    response: Response,
    principal: str = Depends(personal_admin("im:send")),
    store: Store = Depends(personal_store),
):
    response.headers["Cache-Control"] = "no-store"
    try:
        return send(body, principal, store)
    except SendConflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/im/messages")
def messages(
    response: Response,
    _: str = Depends(personal_admin("im:read")),
    store: Store = Depends(personal_store),
):
    response.headers["Cache-Control"] = "no-store"
    return {"messages": store.outbound(50), "channels": options()}


@router.post("/personal-im/inbound")
def inbound(
    body: Annotated[AssistantEvent | MobileShare, Body(discriminator="channel")],
    response: Response,
    background: BackgroundTasks,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_session),
    store: Store = Depends(personal_store),
):
    principal = authenticate(credentials, db)
    expected_type = "human" if isinstance(body, MobileShare) else "service"
    if principal.type != expected_type or not principal.has_scope(f"im:inbound:{body.channel}"):
        raise HTTPException(403, "该身份没有对应助手入站权限")
    response.headers["Cache-Control"] = "no-store"
    try:
        if isinstance(body, MobileShare):
            result = archive_share(body, principal.principal_id, store)
        else:
            result = archive_assistant(body, principal.principal_id, store)
        if settings.profile_public_snapshots and result["target"] in {"save", "taste"} and not result["duplicate"]:
            background.add_task(collect_snapshots, store)
        return result
    except SendConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except ValueError:
        raise HTTPException(422, "时间必须包含时区") from None
