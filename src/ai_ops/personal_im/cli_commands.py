"""Interactive personal IM sends run with the local operator's authority."""

import json
from typing import Annotated
from uuid import UUID

import typer
from pydantic import ValidationError

from .base import SendRequest
from .store import Store

def send_command(
    channel: Annotated[str, typer.Option()],
    to: Annotated[str, typer.Option()],
    text: Annotated[str, typer.Option()],
    request_id: Annotated[UUID | None, typer.Option()] = None,
    confirm: Annotated[bool, typer.Option(help="Confirm this channel, recipient and text.")] = False,
):
    """Archive and send one owner-approved text message."""
    from ..config import settings
    from .router import SendConflict, send

    try:
        request = SendRequest(channel=channel, to=to, text=text, request_id=request_id)
    except ValidationError:
        raise typer.BadParameter("Check channel, recipient and message length.") from None
    if not confirm:
        typer.confirm(f"通过 {request.channel} 向 {request.to} 发送以下消息？\n{request.text}", abort=True)
    try:
        receipt = send(request, "local-owner", Store(settings.data_dir))
    except SendConflict as exc:
        raise typer.BadParameter(str(exc)) from None
    typer.echo(json.dumps({k: receipt[k] for k in ("id", "status", "code", "platform_id")}, ensure_ascii=False))
    if receipt["status"] != "sent":
        raise typer.Exit(1)


def status_command():
    """List channel configuration and explicitly selected recipient aliases."""
    from .router import options

    typer.echo(json.dumps(options(), ensure_ascii=False))


def register_im_commands(app: typer.Typer) -> None:
    """Add owner commands to the IM group, including when the reference library provides it."""
    group = next((entry.typer_instance for entry in app.registered_groups if entry.name == "im"), None)
    if group is None:
        group = typer.Typer(no_args_is_help=True)
        app.add_typer(group, name="im")
    group.command("send")(send_command)
    group.command("status")(status_command)
