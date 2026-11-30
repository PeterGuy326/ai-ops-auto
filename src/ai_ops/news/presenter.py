"""Render the local illustrated presenter over the approved briefing and its original audio."""

from __future__ import annotations

from array import array
from functools import lru_cache
from io import BytesIO
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from PIL import Image

FPS = 24
SAMPLE_RATE = 24000
WIDTH, STUDIO_HEIGHT = 720, 464
HEAD_SIZE = (240, 280)
MOUTHS = ("rest", "small", "wide", "round", "open")
EYES = ("open", "half", "closed")


def ffmpeg_binary():
    if binary := shutil.which("ffmpeg"):
        return binary
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError:
        raise ValueError("请安装 FFmpeg 或 news-video 可选依赖") from None
    return get_ffmpeg_exe()


@lru_cache(maxsize=1)
def studio_art():
    """Rasterize the included original rig once. No network resources or model downloads."""
    from playwright.sync_api import sync_playwright

    def tile(width, height, layers):
        uses = "".join(f'<use href="#{layer}"/>' for layer in layers)
        return f'<svg width="{width}" height="{height}">{uses}</svg>'

    tiles = "".join(
        tile(*HEAD_SIZE, ("head", f"eye-{eye}", "glasses", f"mouth-{mouth}"))
        for eye in EYES
        for mouth in MOUTHS
    )
    width, height = HEAD_SIZE
    html = (
        "<style>*{margin:0;padding:0}svg{display:block}#atlas{display:grid;"
        f"grid-template-columns:repeat({len(MOUTHS)},{width}px);width:max-content}}</style>"
        + Path(__file__).with_name("presenter.svg").read_text(encoding="utf8")
        + tile(WIDTH, STUDIO_HEIGHT, ("studio",))
        + f'<div id="atlas">{tiles}</div>'
    )
    executable = os.environ.get("TECH_NEWS_CHROME")
    if not executable and Path("/opt/google/chrome/chrome").is_file():
        executable = "/opt/google/chrome/chrome"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=executable)
        page = browser.new_page(viewport={"width": width * len(MOUTHS), "height": 800})
        page.set_content(html)
        background = page.locator("svg").nth(1).screenshot()
        atlas = page.locator("#atlas").screenshot(omit_background=True)
        browser.close()
    sheet = Image.open(BytesIO(atlas)).convert("RGBA")
    faces = {}
    for row, eye in enumerate(EYES):
        for col, mouth in enumerate(MOUTHS):
            box = (col * width, row * height, (col + 1) * width, (row + 1) * height)
            faces[eye, mouth] = sheet.crop(box)
    return Image.open(BytesIO(background)).convert("RGB"), faces


def speech_frames(pcm):
    """Use RMS for jaw opening and changes in the waveform for narrow/wide lip shapes."""
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        raise ValueError("原讲解视频没有可读取的旁白")
    step = SAMPLE_RATE // FPS
    measurements = []
    for start in range(0, len(samples), step):
        chunk = samples[start : start + step]
        rms = math.sqrt(sum(v * v for v in chunk) / len(chunk))
        crossings = sum((a < 0) != (b < 0) for a, b in zip(chunk, chunk[1:])) / len(chunk)
        measurements.append((rms, crossings))
    levels = sorted(v for v, _ in measurements)
    reference = max(150, levels[int((len(levels) - 1) * 0.92)])
    for rms, crossings in measurements:
        level = min(1.0, rms / reference)
        if rms < max(55, reference * 0.05):
            mouth = "rest"
        elif level < 0.24:
            mouth = "small"
        elif crossings > 0.15:
            mouth = "wide"
        elif level < 0.65 and crossings < 0.065:
            mouth = "round"
        else:
            mouth = "open" if level >= 0.65 else "wide"
        yield mouth, level


def _frames(pcm):
    studio, faces = studio_art()
    for i, (mouth, level) in enumerate(speech_frames(pcm)):
        t = i / FPS
        blink = (t + 0.7 * math.sin(t * 0.35)) % 3.9
        eye = "open"
        if 2.75 <= blink < 2.95:
            eye = "closed" if 2.81 <= blink < 2.89 else "half"
        x = 240 + round(2.6 * math.sin(t * 1.28))
        y = 16 + round(1.6 * math.sin(t * 1.8) + 2.2 * level)
        head = faces[eye, mouth]
        frame = studio.copy()
        frame.paste(head, (x, y), head)
        yield frame


def current(directory: Path):
    source = directory / "briefing.mp4"
    output = directory / "presenter.mp4"
    return (
        source.is_file()
        and output.is_file()
        and not output.is_symlink()
        and output.stat().st_size > 0
        and output.stat().st_mtime_ns >= source.stat().st_mtime_ns
    )


def render(directory: Path):
    from .workflow import exclusive

    source = directory / "briefing.mp4"
    if not source.is_file() or source.is_symlink():
        raise ValueError("该稿件缺少本机原版讲解视频")
    output = directory / "presenter.mp4"
    with exclusive(directory / "presenter-render"):
        if current(directory):
            return output
        ffmpeg = ffmpeg_binary()
        pcm = subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-af",
                f"aresample={SAMPLE_RATE}:async=1:first_pts=0",
                "-ac",
                "1",
                "-f",
                "s16le",
                "-",
            ],
            capture_output=True,
            check=True,
            timeout=120,
        ).stdout
        with TemporaryDirectory(dir=directory) as temp:
            target = Path(temp) / "presenter.mp4"
            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-video_size",
                f"{WIDTH}x{STUDIO_HEIGHT}",
                "-framerate",
                str(FPS),
                "-i",
                "pipe:0",
                "-i",
                str(source),
                "-filter_complex_threads",
                "2",
                "-filter_complex",
                "[1:v]fps=24,scale=612:816,pad=720:816:54:0:color=0xf7f6f0,setsar=1[card];"
                "[0:v]tpad=stop_mode=clone:stop=-1[host];"
                "[host][card]vstack=inputs=2:shortest=1,format=yuv420p[out]",
                "-map",
                "[out]",
                "-map",
                "1:a:0",
                "-c:a",
                "copy",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-preset",
                "veryfast",
                "-crf",
                "19",
                "-movflags",
                "+faststart",
                str(target),
            ]
            with (Path(temp) / "encoder.log").open("w+b") as log:
                with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log) as encoder:
                    try:
                        for frame in _frames(pcm):
                            encoder.stdin.write(frame.tobytes())
                        encoder.stdin.close()
                        code = encoder.wait(timeout=120)
                        if code:
                            raise ValueError(f"数字人视频编码失败（{code}）")
                    except BaseException:
                        encoder.kill()
                        raise
            target.replace(output)
    return output
