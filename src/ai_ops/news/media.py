"""Render local cards and a narrated MP4 from a verified source and its article."""

from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import wave
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .editorial import Editions
from .sources import Story


async def capture(story: Story, directory: Path, case_url: str | None) -> dict:
    from playwright.async_api import Error as BrowserError, async_playwright

    if case_url:
        url = urlsplit(case_url)
        if url.scheme not in ("http", "https") or url.hostname not in (
            "127.0.0.1",
            "localhost",
            "::1",
        ):
            raise ValueError("案例截图应指向本机 HTTP 页面")
    async with async_playwright() as pw:
        executable = os.environ.get("TECH_NEWS_CHROME")
        if not executable and Path("/opt/google/chrome/chrome").is_file():
            executable = "/opt/google/chrome/chrome"
        browser = await pw.chromium.launch(executable_path=executable)
        page = await browser.new_page(viewport={"width": 1050, "height": 840})
        response = await page.goto(story.url, wait_until="domcontentloaded", timeout=45000)
        if not response or not response.ok:
            raise ValueError("新闻原文页面不可用")
        head = page.locator("h1:visible").first
        heading = (await head.inner_text(timeout=10000)).strip()
        paragraphs = await page.locator("article p, main p, .article-body p").all_inner_texts()
        evidence = "\n".join(p.strip() for p in paragraphs if len(p.strip()) >= 35)
        if len(evidence) < 120:
            evidence = story.excerpt
        if len(evidence) < 120:
            raise ValueError("原文和 RSS 可核对的正文过短")
        # Crop to the article itself, never the site's chrome (global nav, cookie bars).
        # Best case: the headline's own <header> block (title + standfirst + hero picture).
        # Otherwise scroll the headline to the top and take the viewport below it.
        shot = directory / "source.png"
        block = None
        for ancestor in ("header", "article"):
            candidate = head.locator(f"xpath=ancestor::{ancestor}[1]")
            # A block taller than ~2 viewports is the whole page body, not a title block.
            if await candidate.count() and await candidate.first.evaluate(
                "el => el.getBoundingClientRect().height <= window.innerHeight * 2"
            ):
                block = candidate.first
                break
        try:
            if block is not None:
                await block.scroll_into_view_if_needed(timeout=3000)
                await page.wait_for_timeout(400)
                await block.screenshot(path=shot, timeout=20000, animations="disabled")
            else:
                await head.evaluate("""el => window.scrollBy({
                    top: el.getBoundingClientRect().top - 16, behavior: 'instant'
                })""")
                await page.wait_for_timeout(400)
                await page.screenshot(path=shot, timeout=20000, animations="disabled")
        except BrowserError:
            await head.evaluate("""el => window.scrollBy({
                top: el.getBoundingClientRect().top - 16, behavior: 'instant'
            })""")
            await page.wait_for_timeout(400)
            await page.screenshot(path=shot, timeout=20000, animations="disabled")
        result = {
            "title": heading,
            "url": page.url,
            "screenshot": "source.png",
            "evidence": evidence[:7500],
        }
        # Prefer a substantial illustration already present in the source article.
        figures = page.locator("article img, main figure img, main picture img, .article-body img")
        index = await figures.evaluate_all("""images => images.findIndex(img => {
            const box = img.getBoundingClientRect()
            return img.complete && img.naturalWidth >= 480 && img.naturalHeight >= 210
                && box.width >= 300 && box.height >= 140 && box.width / box.height < 4
        })""")
        if index >= 0:
            try:
                picture = await figures.nth(index).screenshot(timeout=3000, animations="disabled")
            except BrowserError:
                pass  # An optional figure may disappear after the page hydrates.
            else:
                (directory / "source-figure.png").write_bytes(picture)
                result["figure"] = "source-figure.png"
        if case_url:
            case = await browser.new_page(viewport={"width": 1050, "height": 840})
            response = await case.goto(case_url, wait_until="domcontentloaded", timeout=20000)
            if (
                not response
                or not response.ok
                or urlsplit(case.url).hostname != urlsplit(case_url).hostname
            ):
                raise ValueError("本机案例页未正常返回")
            await case.screenshot(path=directory / "case.png", timeout=20000)
            result["case"] = {
                "screenshot": "case.png",
                "url": case_url,
                "evidence": (await case.locator("body").inner_text())[:8000],
            }
        await browser.close()
        return result


class CJKFontUnavailable(ValueError):
    """A readable Chinese font is required for a title card."""


def font(size, bold=False):
    explicit = os.environ.get("TECH_NEWS_FONT")
    if explicit:
        try:
            return ImageFont.truetype(explicit, size)
        except OSError:
            raise CJKFontUnavailable("TECH_NEWS_FONT 指定的字体无法读取") from None
    noto = Path("/usr/share/fonts/opentype/noto")
    weights = ("Bold", "Regular") if bold else ("Regular", "Bold")
    for candidate in (
        *(noto / f"NotoSansCJK-{weight}.ttc" for weight in weights),
        Path("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"),
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("C:/Windows/Fonts/msyh.ttc"),
    ):
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size)
            except OSError:
                continue
    raise CJKFontUnavailable("请通过 TECH_NEWS_FONT 指定中文字体文件")


def lines(text, face, width):
    wrapped, current = [], ""
    for char in " ".join(text.split()):
        if current and face.getlength(current + char) > width:
            wrapped.append(current)
            current = ""
        current += char
    if current:
        wrapped.append(current)
    return wrapped


def cards(directory: Path, editions: Editions, story: Story):
    """小红书 3:4 图卡。只有画面文字和原图，不加边框、页码、域名等容器装饰。"""
    shots = []
    for idx, card in enumerate(editions.cards, 1):
        canvas = Image.new("RGB", (900, 1200), "#f7f6f0")
        draw = ImageDraw.Draw(canvas)
        draw.text((60, 56), story.source + "   /   " + story.published[:10], font=font(29), fill="#17594f")
        cursor = 135
        for value, size, bold in ((card.heading, 63, True), (card.text, 39, False)):
            face = font(size, bold)
            for line in lines(value, face, 780):
                draw.text((60, cursor), line, font=face, fill="#142a29")
                cursor += int(size * 1.42)
            cursor += 34
        # Scale the real screenshot to the remaining space without cropping its contents.
        file, label = "source.png", "原文网页截屏"
        if idx == len(editions.cards) and (directory / "case.png").is_file():
            file, label = "case.png", "本机实践素材"
        available = 1085 - cursor
        if available > 130:
            with Image.open(directory / file) as im:
                preview = ImageOps.contain(im.convert("RGB"), (780, available))
                canvas.paste(preview, (60, cursor))
            draw.text((60, cursor + preview.height + 10), label, font=font(22), fill="#496560")
        path = directory / f"card-{idx:02}.png"
        canvas.save(path)
        shots.append(path)
    make_cover(directory, story, editions.wechat.title)
    return shots


# 微信公众号封面是 1:1；归档里作者已发布的 13 篇封面也全是方图。
COVER_SIZE = (900, 900)


def make_cover(directory: Path, story: Story, heading: str):
    art = directory / "editorial-cover.jpg"
    if art.is_file():
        with Image.open(art) as original:
            ImageOps.fit(original.convert("RGB"), COVER_SIZE).save(
                directory / "cover.jpg", quality=92
            )
        return
    cover = Image.new("RGB", COVER_SIZE, "#142e2c")
    draw = ImageDraw.Draw(cover)
    draw.rectangle((0, 0, 15, COVER_SIZE[1]), fill="#53ccb0")
    draw.text((55, 36), f"{story.source}   /   {story.published[:10]}", font=font(26), fill="#8ee6cb")
    visual = next(
        directory / name
        for name in ("case.png", "source-figure.png", "source.png")
        if (directory / name).is_file()
    )
    with Image.open(visual) as original:
        picture = original.convert("RGB")
    top = 100
    size = 52
    while size > 26 and len(lines(heading, font(size, True), 790)) * (size + 10) > 300:
        size -= 2
    heading_height = len(lines(heading, font(size, True), 790)) * (size + 10)
    image_top = top + heading_height + 30
    preview = ImageOps.contain(picture, (790, max(200, COVER_SIZE[1] - 40 - image_top)))
    cover.paste(preview, (55 + (790 - preview.width) // 2, image_top))
    for idx, line in enumerate(lines(heading, font(size, True), 790)):
        draw.text((55, top + idx * (size + 10)), line, font=font(size, True), fill="#f2f6f1")
    cover.save(directory / "cover.jpg", quality=93)


def narrate(script: str, path: Path):
    if shutil.which("powershell.exe") and (os.name == "nt" or shutil.which("wslpath")):
        target = str(path.resolve()) if os.name == "nt" else subprocess.check_output(
            ["wslpath", "-w", str(path.resolve())], text=True
        ).strip()
        command = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
[Console]::InputEncoding = New-Object Text.UTF8Encoding($false)
$argsData = ConvertFrom-Json ([Console]::In.ReadToEnd())
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'zh-CN' } | Select-Object -First 1
if (!$voice) { throw 'Chinese voice unavailable' }
$s.SelectVoice($voice.VoiceInfo.Name)
$s.SetOutputToWaveFile($argsData[1])
$s.Speak($argsData[0])
$s.Dispose()
"""
        encoded = base64.b64encode(command.encode("utf-16le")).decode()
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
        stdin = json.dumps([script, target], ensure_ascii=False).encode("utf-8")
    else:
        exe = shutil.which("espeak-ng")
        if not exe:
            raise ValueError("请安装本机中文语音或 espeak-ng，或上传自己的录音")
        cmd = [exe, "-v", "cmn", "-s", "165", "-w", str(path), "--stdin"]
        stdin = script.encode("utf-8")
    subprocess.run(cmd, input=stdin, check=True, capture_output=True, timeout=180)


def render_video(directory: Path, editions: Editions, shots: list[Path]) -> float:
    from . import presenter
    import tempfile

    ffmpeg = presenter.ffmpeg_binary()
    duration = 0.0
    with tempfile.TemporaryDirectory(dir=directory) as work:
        work = Path(work)
        segments = []
        for i, (shot, card) in enumerate(zip(shots, editions.cards)):
            wav = work / f"{i}.wav"
            narrate(card.narration, wav)
            with wave.open(str(wav)) as w:
                duration += w.getnframes() / w.getframerate()
            segment = work / f"{i}.mp4"
            subprocess.run(
                [
                    ffmpeg,
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-y",
                    "-loop",
                    "1",
                    "-framerate",
                    "12",
                    "-i",
                    str(shot),
                    "-i",
                    str(wav),
                    "-c:v",
                    "libx264",
                    "-tune",
                    "stillimage",
                    "-preset",
                    "veryfast",
                    "-threads",
                    "2",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-ar",
                    "44100",
                    "-shortest",
                    str(segment),
                ],
                check=True,
                timeout=100,
            )
            segments.append(f"file '{segment.name}'")
        (work / "clips.txt").write_text("\n".join(segments))
        subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "1",
                "-i",
                str(work / "clips.txt"),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(work / "result.mp4"),
            ],
            check=True,
            timeout=60,
        )
        (work / "result.mp4").replace(directory / "briefing.mp4")
    # The original cut remains usable if the alternate cut needs a retry in the desk.
    try:
        presenter.render(directory)
    except Exception:
        logging.getLogger(__name__).exception("数字人版生成失败，可从视频稿重试")
    return round(duration, 2)
