"""Local capture adapters. Artifacts stay on the machine running the command."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path, PureWindowsPath

import typer

from .probe import probe_video

capture_app = typer.Typer(help="Record a standalone HTML demo or save an OBS replay.")


def _private_output(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if any((folder / ".git").exists() for folder in (resolved, *resolved.parents)):
        raise typer.BadParameter("choose an output directory outside Git worktrees")
    return resolved


def _export(source: Path, output_dir: Path) -> dict:
    """Publish a new private artifact directory only after verifying the MP4."""
    output_dir.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix="capture-", dir=output_dir))
    video = job / "clip.mp4"
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(source),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-vf",
                "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(video),
            ],
            check=True,
            timeout=600,
            capture_output=True,
        )
        media = probe_video(video)
        if not (media.duration_seconds and media.width and media.height):
            raise ValueError("capture produced no readable video")
        return {
            "artifact": str(video.resolve()),
            "width": media.width,
            "height": media.height,
            "duration_seconds": media.duration_seconds,
        }
    except BaseException:
        shutil.rmtree(job)
        raise


@capture_app.command("page")
def capture_page(
    source: Path = typer.Argument(..., exists=True, dir_okay=False),
    output_dir: Path = typer.Option(..., file_okay=False),
    seconds: float = typer.Option(4, min=1, max=120),
    width: int = typer.Option(1280, min=128, max=3840),
    height: int = typer.Option(720, min=128, max=3840),
    click: str | None = typer.Option(None, help="Click this selector halfway through."),
    channel: str | None = typer.Option(None, help="Use an installed browser, e.g. chrome."),
):
    """Record one trusted, self-contained HTML file in a fresh browser context."""
    from playwright.sync_api import sync_playwright

    output_dir = _private_output(output_dir)
    markup = source.read_text(encoding="utf-8")
    viewport = {"width": width, "height": height}
    with tempfile.TemporaryDirectory() as scratch, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        try:
            context = browser.new_context(
                viewport=viewport,
                record_video_dir=scratch,
                record_video_size=viewport,
                offline=True,
                service_workers="block",
                accept_downloads=False,
            )
            context.route("**/*", lambda route: route.abort())
            page = context.new_page()
            video = page.video
            page.set_content(markup, timeout=15000)
            page.wait_for_timeout(seconds * 500)
            if click:
                page.locator(click).click(timeout=5000)
            page.wait_for_timeout(seconds * 500)
            context.close()
            result = _export(video.path(), output_dir)
        finally:
            browser.close()
    typer.echo(json.dumps(result))


def _replay_file(reported: str, host_dir: str | None, mounted_dir: Path | None) -> Path:
    if host_dir is None and mounted_dir is None:
        return Path(reported)
    if not host_dir or mounted_dir is None:
        raise ValueError("provide both host-dir and mounted-dir for a Windows host")
    path = PureWindowsPath(reported)
    if not path.is_absolute() or path.parent != PureWindowsPath(host_dir):
        raise ValueError("OBS returned a replay outside the configured host directory")
    return mounted_dir / path.name


def _save_replay(client, scene: str, timeout: float = 15) -> str:
    if client.get_current_program_scene().current_program_scene_name != scene:
        raise ValueError("active OBS program scene does not match the requested scene")
    if not client.get_replay_buffer_status().output_active:
        raise ValueError("start the OBS replay buffer in the selected capture profile")
    previous = client.get_last_replay_buffer_replay().saved_replay_path
    client.save_replay_buffer()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = client.get_last_replay_buffer_replay().saved_replay_path
        if current and current != previous:
            return current
        time.sleep(0.25)
    raise TimeoutError("OBS save result unknown; check the host before retrying")


@capture_app.command("replay")
def capture_replay(
    scene: str = typer.Option(..., help="Expected active program scene."),
    output_dir: Path = typer.Option(..., file_okay=False),
    host_dir: str | None = typer.Option(None),
    mounted_dir: Path | None = typer.Option(None, exists=True, file_okay=False),
):
    """Save the existing OBS replay buffer and normalize the resulting file."""
    output_dir = _private_output(output_dir)
    try:
        from obsws_python import ReqClient
    except ImportError:
        raise typer.BadParameter("replay requires the optional obsws-python package") from None
    if (host_dir is None) != (mounted_dir is None):
        raise typer.BadParameter("set both host-dir and mounted-dir for WSL")
    password = os.environ.get("OBS_WEBSOCKET_PASSWORD")
    if not password:
        raise typer.BadParameter("set OBS_WEBSOCKET_PASSWORD for the local session")
    client = ReqClient(
        host=os.environ.get("OBS_WEBSOCKET_HOST", "127.0.0.1"),
        port=int(os.environ.get("OBS_WEBSOCKET_PORT", "4455")),
        password=password,
        timeout=5,
    )
    try:
        reported = _save_replay(client, scene)
    finally:
        client.disconnect()
    source = _replay_file(reported, host_dir, mounted_dir)
    if not source.is_file():
        raise ValueError("replay saved on host but unavailable at the capture worker path")
    typer.echo(json.dumps(_export(source, output_dir)))
