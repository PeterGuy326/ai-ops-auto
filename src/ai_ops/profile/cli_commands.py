"""Local collection and repeatable weekly profile commands."""

import json
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer


profile_app = typer.Typer(no_args_is_help=True)


@profile_app.command("distill")
def distill_command(
    since: Annotated[str | None, typer.Option(help="Inclusive ISO 8601 timestamp with time zone.")] = None,
    until: Annotated[str | None, typer.Option(help="Exclusive ISO 8601 timestamp with time zone.")] = None,
):
    """Write the selected week's evidence and styles to private versioned files."""
    from ..config import settings
    from ..personal_im.store import Store
    from .distill import window
    from .publish import publish

    try:
        start, end = window(
            datetime.fromisoformat(since) if since else None,
            datetime.fromisoformat(until) if until else None,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    store = Store(settings.data_dir)
    report = publish(store, start, end)
    output = store.path.parent / "styles" / report["version"]
    typer.echo(json.dumps({
        "created_at": report["created_at"], "version": report["version"], "window": report["window"],
        "files": {name: str(output / name) for name in report["files"]},
        "source_errors": report["source_errors"],
    }, ensure_ascii=False))


@profile_app.command("status")
def status_command():
    """Read three library summaries, recent provenance and the latest completed distillation."""
    from ..config import settings
    from ..personal_im.store import Store
    from .publish import overview

    typer.echo(json.dumps(overview(Store(settings.data_dir)), ensure_ascii=False))


@profile_app.command("collect-github")
def collect_github(owner: Annotated[str, typer.Option(help="Explicitly authorized GitHub login.")]):
    """Collect only public stars from the signed-in author's GitHub account."""
    from ..config import settings
    from .collect import github

    try:
        result = github.collect(settings.data_dir, owner)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    typer.echo(json.dumps(result))


@profile_app.command("import-taste")
def import_taste(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    platform: Annotated[str, typer.Option()],
    owner: Annotated[str, typer.Option()],
    authorized: Annotated[bool, typer.Option(help="Confirm these actions are yours or explicitly authorized.")] = False,
):
    """Import trusted, normalized action exports for Bilibili, Zhihu or Toutiao."""
    from ..config import settings
    from .collect import imported

    if not authorized:
        raise typer.BadParameter("confirm ownership or explicit authorization using --authorized")
    try:
        result = imported.collect(settings.data_dir, path, platform, owner)
    except (OSError, ValueError):
        raise typer.BadParameter("invalid action export; check the source, stable IDs, links and timestamps") from None
    typer.echo(json.dumps(result))


@profile_app.command("capture")
def capture_command(
    limit: Annotated[int, typer.Option(min=1, max=100)] = 10,
    retry_failed: bool = False,
):
    """Store public-page snapshots for already authorized shares."""
    from ..config import settings
    from ..personal_im.store import Store
    from .collect.snapshots import collect

    result = collect(Store(settings.data_dir), limit=limit, retry_failed=retry_failed)
    typer.echo(json.dumps(result))
    if result["state"] != "complete":
        raise typer.Exit(1)
