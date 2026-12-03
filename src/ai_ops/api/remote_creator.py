"""Stateless HTTP transport for project-bound creator connections."""

from contextlib import asynccontextmanager, contextmanager
from functools import partial
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from mcp.server.transport_security import TransportSecuritySettings

from ..agent_contract.client import ClientError
from ..agent_contract.creation import WorkbenchModelError
from ..agent_contract.mcp_server import RemoteCreatorContext, remote_context, remote_creator_server
from ..agent_contract.schemas import MAX_CONTRACT_REQUEST_BODY_BYTES
from ..agent_contract.service import AgentContractError
from ..config import settings
from .agent_v1 import Creator, CreatorService

MCP_PATH = "/mcp/creator"
router = APIRouter()


@asynccontextmanager
async def creator_remote_lifespan(app):
    origin = settings.creator_mcp_public_origin
    app.state.creator_transport = None
    if not origin:
        yield
        return
    sdk_app = remote_creator_server.streamable_http_app(
        streamable_http_path=MCP_PATH, stateless_http=True, json_response=True,
        max_request_body_size=MAX_CONTRACT_REQUEST_BODY_BYTES + 2048,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[urlsplit(origin).netloc], allowed_origins=[origin],
        ),
    )
    async with sdk_app.router.lifespan_context(sdk_app):
        app.state.creator_transport = sdk_app
        try:
            yield
        finally:
            app.state.creator_transport = None


def validate_remote_request(request: Request):
    origin = settings.creator_mcp_public_origin
    if not origin or getattr(request.app.state, "creator_transport", None) is None:
        raise HTTPException(404, "远程创作连接未启用")
    url = urlsplit(origin)
    if (request.url.scheme != url.scheme or request.headers.getlist("host") != [url.netloc]
            or request.headers.getlist("origin") not in ([], [origin])):
        raise HTTPException(403, "远程创作连接的请求来源未获允许")
    if request.url.query or len(request.headers.getlist("authorization")) > 1:
        raise HTTPException(400, "请在 Authorization 请求头中提供唯一的项目令牌")


class BoundCreatorClient:
    """Invoke the same control plane as the v1 routes with this request's identity."""

    def __init__(self, service, principal):
        self.service = service
        self.principal = principal
        self.list_projects = partial(service.list_projects, principal)
        self.get_writing_context = partial(service.get_writing_context, principal)
        self.list_drafts = partial(service.list_drafts, principal)
        self.get_draft = partial(service.get_draft, principal)
        self.propose_revision = partial(service.propose_revision, principal)
        self.list_publication_accounts = partial(service.list_publication_accounts, principal)
        self.import_article_file = partial(service.import_article_file, principal)

    def stage_content(self, request, key):
        return self.service.stage_content(self.principal, request, idempotency_key=key)

    @staticmethod
    @contextmanager
    def client_errors():
        try:
            yield
        except AgentContractError as exc:
            if exc.status_code >= 500 and not isinstance(exc, WorkbenchModelError):
                raise ClientError("internal_error", "The request could not be completed", status_code=exc.status_code) from None
            raise ClientError(exc.code, exc.message, status_code=exc.status_code) from None

    def invoke(self, operation):
        with self.client_errors():
            return operation(self)

    async def invoke_async(self, name, request, key):
        methods = {"generate_draft": self.service.generate_draft, "optimize_draft": self.service.optimize_draft,
                   "publish_wechat_article": self.service.publish_wechat_article}
        with self.client_errors():
            if name == "get_publication_status":
                return await self.service.get_publication_status(self.principal, request)
            return await methods[name](self.principal, request, key)


class CreatorTransportResponse(Response):
    def __init__(self, sdk_app, context):
        super().__init__()
        self.sdk_app = sdk_app
        self.context = context

    async def __call__(self, scope, receive, send):
        token = remote_context.set(self.context)
        try:
            await self.sdk_app(dict(scope), receive, send)
        finally:
            remote_context.reset(token)


@router.api_route(MCP_PATH, methods=["POST", "GET", "DELETE"], dependencies=[Depends(validate_remote_request)],
                  include_in_schema=False)
async def creator_transport(request: Request, principal: Creator, service: CreatorService) -> Response:
    if principal.project_id is None or "creator:remote" not in principal.scopes:
        raise HTTPException(403, "此项目连接未授权远程访问")
    client = BoundCreatorClient(service, principal)
    context = RemoteCreatorContext(settings.creator_mcp_public_origin, principal.scopes, client.invoke, client.invoke_async)
    return CreatorTransportResponse(request.app.state.creator_transport, context)
