"""Render one finite, local audio/video production from the selected edition inputs."""

from pathlib import Path
import subprocess
import wave

from PIL import Image, ImageDraw

from ..news.media import font, lines, narrate
from ..news.presenter import ffmpeg_binary

# Explicit containers keep uploads on the local, single-file decoding path.
DEMUXERS = {
    ".jpg": "image2",
    ".jpeg": "image2",
    ".png": "image2",
    ".webp": "image2",
    ".gif": "gif",
    ".mp4": "mov",
    ".webm": "matroska",
    ".wav": "wav",
    ".mp3": "mp3",
}
MAX_SECONDS = 30 * 60


def _run(ffmpeg, args, timeout=600):
    try:
        subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(
            "本机媒体处理失败，请核对所选文件的音轨、画面、格式及可用磁盘空间"
        ) from exc


def _input(path):
    return [
        "-protocol_whitelist",
        "file,pipe",
        "-f",
        DEMUXERS[path.suffix.lower()],
        "-i",
        str(path),
    ]


def title_card(target, title, *, image_format=None):
    image = Image.new("RGB", (960, 540), "#18362e")
    draw = ImageDraw.Draw(image)
    face = font(46, True)
    wrapped = lines(title, face, 820)[:6]
    for i, text in enumerate(wrapped):
        draw.text((66, (540 - 62 * len(wrapped)) // 2 + i * 62), text, font=face, fill="white")
    image.save(target, format=image_format)


def render(
    work: Path,
    *,
    medium,
    title,
    body,
    voiceover=None,
    background=None,
    visual=None,
    fade=True,
    generate_music=False,
):
    ffmpeg = ffmpeg_binary()
    voice = work / "voice.wav"
    if voiceover is None:
        try:
            narrate(body, voice)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("本机语音合成失败，请安装中文语音或选择已上传的配音") from exc
    else:
        _run(
            ffmpeg,
            [
                *_input(voiceover),
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                "24000",
                "-t",
                str(MAX_SECONDS + 1),
                "-c:a",
                "pcm_s16le",
                str(voice),
            ],
        )
    try:
        with wave.open(str(voice)) as pcm:
            duration = pcm.getnframes() / pcm.getframerate()
    except (OSError, EOFError, wave.Error) as exc:
        raise ValueError("未获得可用的配音音轨") from exc
    if not 0 < duration <= MAX_SECONDS:
        raise ValueError("单次制作支持大于零且不超过 30 分钟的配音")
    args = _input(voice)
    if generate_music:
        background = work / "background.wav"
        chord = ("aevalsrc=(0.20*sin(2*PI*130.81*t)+0.13*sin(2*PI*196*t)+0.08*sin(2*PI*261.63*t))"
                 "*sin(PI*t/8)*sin(PI*t/8):s=24000:d=8")
        _run(ffmpeg, ["-f", "lavfi", "-i", chord, "-c:a", "pcm_s16le", str(background)], timeout=30)
    audio_map = "0:a:0"
    if background:
        args += ["-stream_loop", "-1", *_input(background)]
        audio_map = "[mix]"
        args += [
            "-filter_complex",
            "[1:a]volume=0.15[bg];[0:a][bg]amix=inputs=2:duration=first:normalize=0[mix]",
        ]
    cover = None
    if medium == "video":
        visual = visual or (work / "title.png")
        if not visual.exists():
            title_card(visual, title)
        index = 2 if background else 1
        if visual.suffix in (".jpg", ".jpeg", ".png", ".webp"):
            args += ["-loop", "1", "-framerate", "24"]
        else:
            args += ["-stream_loop", "-1"]
        args += _input(visual)
        filters = "scale=960:540:force_original_aspect_ratio=decrease,pad=960:540:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24"
        if fade:
            filters += ",fade=t=in:d=0.35"
        output = work / "成片.mp4"
        _run(
            ffmpeg,
            [
                *args,
                "-map",
                f"{index}:v:0",
                "-map",
                audio_map,
                "-vf",
                filters,
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-t",
                str(duration),
                "-movflags",
                "+faststart",
                str(output),
            ],
        )
        cover = work / "cover.jpg"
        # Extract from the original visual so a fade-in does not turn the cover black.
        _run(
            ffmpeg,
            [
                *_input(visual),
                "-map",
                "0:v:0",
                "-vf",
                filters.split(",fade=")[0],
                "-frames:v",
                "1",
                str(cover),
            ],
            timeout=60,
        )
    else:
        output = work / "播客.mp3"
        _run(
            ffmpeg,
            [
                *args,
                "-map",
                audio_map,
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                "-t",
                str(duration),
                str(output),
            ],
        )
    return output, cover, round(duration, 3)
