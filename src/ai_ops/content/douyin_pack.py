"""Build local Douyin carousel cards and an MP4 from one version of an article."""

import base64
import hashlib
from html import escape
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata
import wave

from markdown_it import MarkdownIt
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from ..agent_contract.digest import canonical_sha256
from ..news.presenter import ffmpeg_binary
from ..publishers.douyin_open_api import validate_content
from ..core.enums import ContentType
from ..core.schemas import PublishContent

WIDTH, HEIGHT = 1080, 1920
MAX_ARTICLE_CHARS = 100_000
MAX_EVIDENCE = 4


class Source(BaseModel):
    title: str = Field(min_length=1, max_length=256)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    article_id: int | None = Field(default=None, gt=0)
    version: str | None = None


class MediaFile(BaseModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Pack(BaseModel):
    source: Source
    topic_id: int | None = Field(default=None, gt=0)
    caption: str = Field(min_length=1, max_length=1000)
    carousel: list[MediaFile] = Field(min_length=2, max_length=12)
    video: MediaFile
    duration_seconds: float = Field(gt=0, le=300)
    narrated: bool


def _sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _plain(token):
    return re.sub(
        r"\s+", " ", "".join(
            child.content if child.type in {"text", "code_inline"} else
            " " if child.type in {"softbreak", "hardbreak"} else ""
            for child in token.children or []
        )
    ).strip()


def _wrap(text, limit, rows):
    lines, line = [], ""
    closing = "，。！？、；：）】》」』％"
    width = 0
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._/+:-]{0,14}|.", text.strip())
    for token in tokens:
        size = sum(2 if unicodedata.east_asian_width(c) in {"W", "F", "A"} else 1 for c in token)
        if line and width + size > limit and token not in closing:
            lines.append(line.strip())
            if len(lines) == rows:
                lines[-1] = lines[-1][:-1].rstrip() + "…"
                return lines
            line, width = "", 0
        if line or not token.isspace():
            line += token
            width += size
    if line.strip():
        lines.append(line.strip())
    return lines


def _cards(body):
    sections = [[]]
    names = ["开篇"]
    next_is_heading = False
    for token in MarkdownIt("commonmark").parse(body):
        if token.type == "heading_open":
            next_is_heading = True
        elif token.type == "inline":
            text = _plain(token)
            if next_is_heading:
                next_is_heading = False
                sections.append([])
                names.append(text or "正文")
            elif text and not re.fullmatch(r"https?://\S+", text):
                # Ignore bylines while retaining a summary combined with a Markdown hard break.
                if text.startswith(("作者：", "作者:")):
                    text = re.split(r"摘要[：:]", text, maxsplit=1)[-1] if "摘要" in text else ""
                sections[-1].append(text)
    groups = [(title, " ".join(parts).strip()) for title, parts in zip(names, sections) if any(parts)]
    if not groups:
        raise ValueError("原稿需要至少一段可用于图文的正文")
    # Sample longer articles across their full outline. Use excerpts verbatim.
    size = min(6, len(groups))
    indices = [round(i * (len(groups) - 1) / (size - 1)) for i in range(size)] if size > 1 else [0]
    return [groups[i] for i in indices]


def _text(lines, x, y, size, fill, spacing, weight=400):
    return "".join(
        f'<text x="{x}" y="{y + index * spacing}" font-size="{size}" fill="{fill}" '
        f'font-weight="{weight}">{escape(line)}</text>'
        for index, line in enumerate(lines)
    )


def _evidence(path):
    if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise ValueError("素材须为本地 JPG、PNG 或 WebP")
    with Image.open(path) as original:
        if original.width * original.height > 40_000_000:
            raise ValueError("素材超过 4000 万像素")
        image = ImageOps.contain(ImageOps.exif_transpose(original).convert("RGB"), (864, 840))
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=88)
        data = base64.b64encode(buffer.getvalue()).decode("ascii")
    x = (WIDTH - image.width) // 2
    y = 650 + (840 - image.height) // 2
    return f'<image x="{x}" y="{y}" width="{image.width}" height="{image.height}" href="data:image/jpeg;base64,{data}"/>'


def _svg(title, lines, index, count, evidence):
    cover = index == 1
    title_y = 575 if cover else 390
    size = 74 if cover else 68
    title_content = _text(_wrap(title, 22 if cover else 24, 3), 112, title_y, size, "#fbf8ee", 99, 700)
    copy = _text(lines, 112, 970 if cover else 790, 47, "#d5e3d7", 78)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
<defs><linearGradient id="bg" x2="1" y2="1"><stop stop-color="#132b29"/><stop offset="1" stop-color="#0a181a"/></linearGradient></defs>
<rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg)"/>
<rect x="54" y="68" width="972" height="1784" rx="36" fill="none" stroke="#42675d" stroke-width="2"/>
<circle cx="930" cy="260" r="155" fill="#30544a" opacity=".46"/>
<path d="M112 239 H300 M112 1490 H968" stroke="#91c5ae" stroke-width="3"/>
<g font-family="Noto Sans CJK SC, WenQuanYi Micro Hei, sans-serif">
{title_content}{copy}
{_text([f"{index:02d} / {count:02d}"], 112, 1570, 31, "#adcebd", 0)}
</g>
{_evidence(evidence) if evidence else ""}
</svg>'''


def _run(argv, timeout=120):
    try:
        subprocess.run(argv, check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"{Path(argv[0]).name} 处理失败，请核对本机依赖和素材格式") from exc


def _render_video(stage, cards, voice, transcriptions):
    ffmpeg = ffmpeg_binary()
    with tempfile.TemporaryDirectory(dir=stage) as work:
        directory = Path(work)
        segments = []
        lengths = []
        total = 0.0
        for index, (image, text) in enumerate(zip(cards, transcriptions, strict=True)):
            if voice:
                from ..news.media import narrate

                audio = directory / "voice.wav"
                try:
                    narrate(text, audio)
                    with wave.open(str(audio), "rb") as wav:
                        seconds = max(3.0, wav.getnframes() / wav.getframerate() + 0.35)
                except (OSError, wave.Error, subprocess.SubprocessError) as exc:
                    raise ValueError("本机中文语音生成失败，请核对中文语音或改用静音版") from exc
                audio_args = ["-i", str(audio), "-af", "apad"]
            else:
                seconds = min(8.0, max(4.0, len(text) / 12))
                audio_args = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            # Match the duration to the constant output frame rate.
            seconds = round(seconds * 30) / 30
            total += seconds
            if total > 300:
                raise ValueError("视频超过五分钟，请缩短配音文案")
            segment = directory / f"{index:02d}.mp4"
            _run([
                ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-loop", "1",
                "-framerate", "30", "-i", str(image), *audio_args,
                "-t", f"{seconds:.6f}", "-map", "0:v:0", "-map", "1:a:0",
                "-vf", f"fade=t=in:d=0.2,fade=t=out:st={seconds - 0.25:.6f}:d=0.25",
                "-c:v", "libx264", "-threads", "4", "-preset", "veryfast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2", str(segment),
            ])
            segments.append(f"file '{segment.name}'")
            lengths.append(seconds)
        playlist = directory / "concat.txt"
        playlist.write_text("\n".join(segments) + "\n", encoding="utf-8")
        video = stage / "video.mp4"
        _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "concat", "-safe", "1",
              "-i", str(playlist), "-c", "copy", "-movflags", "+faststart", str(video)])
    cursor = 0.0
    cues = []
    for index, (text, length) in enumerate(zip(transcriptions, lengths, strict=True), 1):
        cues.append(f"{index}\n{_srt_time(cursor)} --> {_srt_time(cursor + length)}\n{text}")
        cursor += length
    (stage / "captions.srt").write_text("\n\n".join(cues) + "\n", encoding="utf-8")
    return round(total, 3)


def _srt_time(seconds):
    mills = round(seconds * 1000)
    return f"{mills // 3600000:02d}:{mills // 60000 % 60:02d}:{mills // 1000 % 60:02d},{mills % 1000:03d}"


def _preview(cards, destination):
    columns = min(4, len(cards))
    preview = Image.new("RGB", (columns * 216, ((len(cards) + columns - 1) // columns) * 384), "#132b29")
    for index, card in enumerate(cards):
        with Image.open(card) as image:
            preview.paste(image.resize((216, 384), Image.Resampling.LANCZOS),
                          ((index % columns) * 216, (index // columns) * 384))
    preview.save(destination, quality=90)


def source_digest(title, body):
    return canonical_sha256({"title": title, "body": body})


def create_pack(output, *, title, body, article_id=None, version=None, topic_id=None, evidence=(), voice=False):
    title = title.strip()
    if not title or len(title) > 256 or len(body) > MAX_ARTICLE_CHARS or "\x00" in title + body:
        raise ValueError("原稿需要有效标题和不超过十万字的正文")
    if len(evidence) > MAX_EVIDENCE:
        raise ValueError(f"最多选用 {MAX_EVIDENCE} 张原始配图")
    renderer = shutil.which("svg2png")
    if not renderer:
        raise ValueError("找不到 SVG 渲染命令 svg2png")
    groups = _cards(body)
    opening = re.split(r"(?<=[。！？])\s*", groups[0][1], maxsplit=2)
    caption = opening[0]
    excerpt = caption if len(caption) <= 180 else caption[:179].rstrip() + "…"
    plan = [(title, _wrap(excerpt, 34, 4), None)]
    if len(opening) > 1 and any(opening[1:]):
        groups[0] = groups[0][0], "".join(opening[1:])
    plan += [(heading, _wrap(text, 34, 7), None) for heading, text in groups]
    plan += [(path.stem, [], path) for path in evidence]
    output = output.absolute()
    if output.exists() or output.is_symlink():
        raise ValueError("输出目录已经存在，请为这一版使用新目录")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".douyin-") as temporary:
        stage = Path(temporary) / "pack"
        (stage / "carousel").mkdir(parents=True, mode=0o700)
        (stage / "svg").mkdir()
        paths, speech = [], []
        for index, (heading, lines, original) in enumerate(plan, 1):
            card = stage / "carousel" / f"{index:02d}.png"
            svg = stage / "svg" / f"{index:02d}.svg"
            svg.write_text(_svg(heading, lines, index, len(plan), original), encoding="utf-8")
            _run([renderer, str(svg), str(card), f"{WIDTH}x{HEIGHT}"], timeout=45)
            with Image.open(card) as image:
                if image.size != (WIDTH, HEIGHT):
                    raise ValueError("图文卡片尺寸错误")
            paths.append(card)
            speech.append("。".join([heading, " ".join(lines)]).rstrip("。"))
        duration = _render_video(stage, paths, voice, speech)
        _preview(paths, stage / "preview.jpg")
        (stage / "caption.txt").write_text(f"{title}\n\n{excerpt}\n", encoding="utf-8")
        local_video = stage / "video.mp4"
        issue = validate_content(PublishContent(title=title, body=excerpt, videos=[str(local_video)],
                                                content_type=ContentType.VIDEO))
        if issue:
            raise ValueError(issue)
        pack = Pack(
            source=Source(title=title, article_id=article_id, version=version, sha256=source_digest(title, body)),
            topic_id=topic_id,
            caption=excerpt, duration_seconds=duration, narrated=voice,
            carousel=[MediaFile(path=path.relative_to(stage).as_posix(), sha256=_sha256(path)) for path in paths],
            video=MediaFile(path="video.mp4", sha256=_sha256(local_video)),
        )
        (stage / "manifest.json").write_text(pack.model_dump_json(indent=2) + "\n", encoding="utf-8")
        output.mkdir(mode=0o700)
        try:
            stage.replace(output)
        except OSError:
            output.rmdir()
            raise
    return pack
