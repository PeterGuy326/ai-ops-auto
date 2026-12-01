"""把一天的素材剪成一支竖屏 vlog（ffmpeg）。

分工：
  选片（library.py，按拍摄时间）→ **本模块**：出代理、裁段、拼接、加标题 → workspace/

几条刻意的取舍：
1. **照片也要能上片**：手机相册一半是照片。照片走 `-loop 1 -t N`，视频按 `-t N` 截。
2. **先出统一规格的中间段**，再一次性 concat。直接拿不同分辨率/帧率的源拼，
   ffmpeg 会出黑帧或比例变形——这是手机上剪片子最常见的翻车点。
3. **竖屏优先**：手机拍的多是 1080x1920；`force_original_aspect_ratio=decrease` +
   `pad` 保证不拉伸，宽高比不对的用黑边补齐。
4. **成片只写 workspace/**：网盘同步永远不碰这里（layout.py 的硬约束）。
5. 静音不代表没声音：源视频的声音**先丢掉**（vlog 通常要统一配乐/旁白），
   需要保留时传 `keep_audio=True`。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .library import Clip

logger = logging.getLogger(__name__)

DEFAULT_SIZE = (1080, 1920)
DEFAULT_FPS = 30


@dataclass(frozen=True)
class VlogSpec:
    size: tuple[int, int] = DEFAULT_SIZE
    fps: int = DEFAULT_FPS
    photo_seconds: float = 2.5  # 每张照片停留多久
    video_max_seconds: float = 6.0  # 每段视频最多留多久
    keep_audio: bool = False
    title: str | None = None

    @property
    def width(self) -> int:
        return self.size[0]

    @property
    def height(self) -> int:
        return self.size[1]


@dataclass
class VlogResult:
    output_path: Path
    segments: int
    skipped: list[str] = field(default_factory=list)
    total_seconds: float = 0.0

    def as_dict(self) -> dict:
        return {
            "output_path": str(self.output_path),
            "segments": self.segments,
            "skipped": self.skipped,
            "total_seconds": self.total_seconds,
        }


class FfmpegMissing(RuntimeError):
    pass


def _require_ffmpeg(ffmpeg: str) -> str:
    found = shutil.which(ffmpeg)
    if not found:
        raise FfmpegMissing(
            f"ffmpeg not found ({ffmpeg}); see docs/topics/百度网盘素材同步-SOP.md §6"
        )
    return found


def _run(cmd: list[str], *, timeout: float = 600) -> None:
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False
    )
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-6:]
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {' | '.join(tail)}")


def segment_command(
    clip: Clip,
    out: Path,
    spec: VlogSpec,
    *,
    ffmpeg: str = "ffmpeg",
    seconds: float | None = None,
) -> list[str]:
    """生成「源素材 → 统一规格中间段」的 ffmpeg 参数。纯函数，方便测。"""

    duration = (
        seconds
        if seconds is not None
        else (spec.photo_seconds if clip.kind == "image" else spec.video_max_seconds)
    )
    vf = (
        f"scale={spec.width}:{spec.height}:force_original_aspect_ratio=decrease,"
        f"pad={spec.width}:{spec.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"setsar=1,fps={spec.fps},format=yuv420p"
    )
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if clip.kind == "image":
        cmd += ["-loop", "1", "-t", f"{duration:.3f}", "-i", str(clip.local_path)]
    else:
        cmd += ["-t", f"{duration:.3f}", "-i", str(clip.local_path)]
    cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    # 中间段统一静音：vlog 的配乐/旁白在成片阶段处理，段内保留音轨会让 concat 更脆。
    cmd += ["-an"] if not spec.keep_audio else ["-c:a", "aac"]
    cmd += [str(out)]
    return cmd


def concat_file(segments: list[Path]) -> list[str]:
    """concat demuxer 用的清单文件内容，返回要写的行。"""

    return [f"file '{seg.as_posix()}'" for seg in segments]


def _escape_filter_path(path: Path) -> str:
    """filtergraph 里路径要转义：冒号是参数分隔符，反斜杠要翻倍。"""

    return path.as_posix().replace("\\", "/").replace(":", "\\:")


def ass_title(text: str, spec: VlogSpec, *, seconds: float = 4.0) -> str:
    """生成只含一行标题的 ASS 字幕。字号按画面高度缩放。"""

    size = max(28, spec.height // 22)
    # ASS 时间基准百分秒
    end = int(round(seconds * 100))
    end_ts = f"0:00:{end // 100:02d}.{end % 100:02d}"
    safe = text.replace("{", "(").replace("}", ")")
    return (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {spec.width}\n"
        f"PlayResY: {spec.height}\n"
        "WrapStyle: 0\n"
        "\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, BackColour, Bold, BorderStyle,"
        " Outline, Shadow, Alignment, MarginL, MarginR, MarginV\n"
        f"Style: Title,sans-serif,{size},&H00FFFFFF,&H80000000,-1,3,2,0,8,40,40,40\n"
        "\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,{end_ts},Title,,0,0,0,,{safe}\n"
    )


def build_vlog(
    clips: list[Clip],
    day_label: str,
    *,
    workspace: Path,
    spec: VlogSpec | None = None,
    ffmpeg: str = "ffmpeg",
    draw_title: bool = True,
) -> VlogResult:
    """把这些片段剪成 <workspace>/vlog-<day_label>.mp4。"""

    spec = spec or VlogSpec()
    exe = _require_ffmpeg(ffmpeg)
    workspace.mkdir(parents=True, exist_ok=True)
    work = workspace / f".work-{day_label}"
    work.mkdir(parents=True, exist_ok=True)

    segments: list[Path] = []
    skipped: list[str] = []
    total = 0.0

    for index, clip in enumerate(clips):
        if not clip.local_path.exists():
            skipped.append(f"{clip.fs_id}: missing file {clip.local_path}")
            continue
        out = work / f"seg-{index:03d}.mp4"
        try:
            _run(segment_command(clip, out, spec, ffmpeg=exe))
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            # 单段失败只跳过这一段，整支片子还得能出
            skipped.append(f"{clip.fs_id}: {exc}")
            logger.warning("vlog: segment failed for %s: %s", clip.local_path, exc)
            continue
        if not out.exists() or out.stat().st_size == 0:
            skipped.append(f"{clip.fs_id}: empty segment")
            continue
        segments.append(out)
        total += (
            spec.photo_seconds
            if clip.kind == "image"
            else min(clip.duration_seconds or spec.video_max_seconds, spec.video_max_seconds)
        )

    if not segments:
        shutil.rmtree(work, ignore_errors=True)
        raise RuntimeError(f"no usable segments for {day_label}; skipped={skipped}")

    listing = work / "list.txt"
    listing.write_text("\n".join(concat_file(segments)) + "\n", encoding="utf-8")

    output = workspace / f"vlog-{day_label}.mp4"
    cmd = [
        exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(listing),
    ]
    vf = None
    if draw_title and spec.title:
        # 不用 drawtext：这台机器的静态 ffmpeg 没编 libfreetype，只有 libass。
        # 用 ASS 字幕烧日期，中文也能出（libass 自带字体回退）。
        ass_path = work / "title.ass"
        ass_path.write_text(ass_title(spec.title, spec), encoding="utf-8")
        vf = f"subtitles={_escape_filter_path(ass_path)}"
        cmd += ["-vf", vf]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "aac"] if spec.keep_audio else ["-an"]
    cmd += [str(output)]

    try:
        _run(cmd, timeout=1800)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        # 标题渲染失败（缺 libass / 字体）不该让整支片子丢掉：去掉标题再拼一次
        if vf is not None:
            logger.warning("vlog: title overlay failed (%s); retrying without it", exc)
            retry = [c for c in cmd if c != "-vf" and c != vf]
            _run(retry, timeout=1800)
        else:
            raise

    shutil.rmtree(work, ignore_errors=True)
    return VlogResult(
        output_path=output, segments=len(segments), skipped=skipped, total_seconds=total
    )
