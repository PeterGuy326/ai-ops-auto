"""vlog 剪辑测试：参数构造用纯函数测，成片用**真 ffmpeg** 跑一遍。

这里不 mock ffmpeg——剪片子这件事的主体就是 ffmpeg 的参数，mock 掉等于什么都没测。
素材是 lavfi 现场生成的 1 秒小样，整个文件几秒钟出结果。
"""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ai_ops.materials.library import Clip
from ai_ops.materials.vlog import (
    VlogSpec,
    build_vlog,
    concat_file,
    segment_command,
)

FFMPEG = shutil.which("ffmpeg")


def _clip(path: Path, kind: str, duration: float | None = None) -> Clip:
    return Clip(
        fs_id=path.name,
        local_path=path,
        kind=kind,
        taken_at=datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc),
        time_source="exif",
        duration_seconds=duration,
        width=1080,
        height=1920,
        orientation=None,
    )


# ============== 参数构造（纯函数） ==============


def test_image_segment_loops_for_photo_seconds(tmp_path: Path):
    spec = VlogSpec(photo_seconds=3.0)
    clip = _clip(tmp_path / "a.jpg", "image")
    cmd = segment_command(clip, tmp_path / "s.mp4", spec)
    joined = " ".join(cmd)
    assert "-loop 1" in joined
    assert "-t 3.000" in joined
    assert "scale=1080:1920:force_original_aspect_ratio=decrease" in joined
    assert "pad=1080:1920" in joined  # 不拉伸，黑边补齐
    assert "-an" in cmd


def test_video_segment_is_capped(tmp_path: Path):
    spec = VlogSpec(video_max_seconds=5.0)
    clip = _clip(tmp_path / "a.mp4", "video", duration=30.0)
    cmd = segment_command(clip, tmp_path / "s.mp4", spec)
    joined = " ".join(cmd)
    assert "-loop" not in joined
    assert "-t 5.000" in joined


def test_keep_audio_flips_the_codec(tmp_path: Path):
    clip = _clip(tmp_path / "a.mp4", "video", duration=2.0)
    cmd = segment_command(clip, tmp_path / "s.mp4", VlogSpec(keep_audio=True))
    assert "-an" not in cmd
    assert "aac" in cmd


def test_concat_listing_quotes_paths(tmp_path: Path):
    lines = concat_file([tmp_path / "a b.mp4", tmp_path / "c.mp4"])
    assert lines[0] == f"file '{tmp_path.as_posix()}/a b.mp4'"


# ============== 真 ffmpeg 出片 ==============


def _make_video(path: Path, seconds: float = 1.0, size: str = "320x240") -> None:
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size={size}:rate=10:duration={seconds}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def _make_image(path: Path) -> None:
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=400x300:duration=1",
            "-frames:v",
            "1",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def _duration(path: Path) -> float:
    proc = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, check=False
    )
    text = proc.stderr.decode("utf-8", "replace")
    for line in text.splitlines():
        if "Duration:" in line:
            hms = line.split("Duration:")[1].split(",")[0].strip()
            h, m, s = hms.split(":")
            return int(h) * 3600 + int(m) * 60 + float(s)
    return 0.0


@pytest.mark.skipif(FFMPEG is None, reason="需要 ffmpeg")
def test_build_vlog_from_photo_and_video_makes_portrait_mp4(tmp_path: Path):
    photo = tmp_path / "p.jpg"
    video = tmp_path / "v.mp4"
    _make_image(photo)
    _make_video(video)
    workspace = tmp_path / "workspace"
    spec = VlogSpec(photo_seconds=1.0, video_max_seconds=1.0, title="2024-05-01")

    result = build_vlog(
        [_clip(photo, "image"), _clip(video, "video", duration=1.0)],
        "2024-05-01",
        workspace=workspace,
        spec=spec,
        ffmpeg=FFMPEG,
    )

    assert result.output_path.exists()
    assert result.segments == 2
    assert result.output_path.stat().st_size > 1000
    # 横屏源 + 竖屏目标：成片必须是竖屏 1080x1920
    probe = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(result.output_path)], capture_output=True, check=False
    )
    assert "1080x1920" in probe.stderr.decode("utf-8", "replace")
    assert _duration(result.output_path) == pytest.approx(2.0, abs=0.6)
    # 中间产物清理干净
    assert not list(workspace.glob(".work-*"))


@pytest.mark.skipif(FFMPEG is None, reason="需要 ffmpeg")
def test_missing_file_is_skipped_not_fatal(tmp_path: Path):
    photo = tmp_path / "p.jpg"
    _make_image(photo)
    ghost = _clip(tmp_path / "gone.mp4", "video", duration=1.0)

    result = build_vlog(
        [_clip(photo, "image"), ghost],
        "d",
        workspace=tmp_path / "ws",
        spec=VlogSpec(photo_seconds=0.5),
        ffmpeg=FFMPEG,
    )
    assert result.segments == 1
    assert any("gone.mp4" in s for s in result.skipped)


@pytest.mark.skipif(FFMPEG is None, reason="需要 ffmpeg")
def test_bad_source_is_skipped_not_fatal(tmp_path: Path):
    good = tmp_path / "p.jpg"
    _make_image(good)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video at all")

    result = build_vlog(
        [_clip(good, "image"), _clip(broken, "video", duration=1.0)],
        "d",
        workspace=tmp_path / "ws",
        spec=VlogSpec(photo_seconds=0.5),
        ffmpeg=FFMPEG,
    )
    assert result.segments == 1
    assert any("broken.mp4" in s for s in result.skipped)


@pytest.mark.skipif(FFMPEG is None, reason="需要 ffmpeg")
def test_all_segments_fail_raises(tmp_path: Path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"nope")
    with pytest.raises(RuntimeError, match="no usable segments"):
        build_vlog([_clip(broken, "video", 1.0)], "d", workspace=tmp_path / "ws", ffmpeg=FFMPEG)


# ============== 标题：用 ASS 不用 drawtext ==============


def test_ass_title_has_valid_header_and_scaled_font():
    from ai_ops.materials.vlog import ass_title

    text = ass_title("2024-05-01", VlogSpec(size=(1080, 1920)))
    assert "[Script Info]" in text and "[Events]" in text
    assert "PlayResX: 1080" in text and "PlayResY: 1920" in text
    assert "Dialogue: 0,0:00:00.00,0:00:04.00,Title" in text
    assert ",2024-05-01" in text


def test_ass_title_escapes_braces():
    from ai_ops.materials.vlog import ass_title

    assert "{" not in ass_title("a{b}c", VlogSpec()).split("[Events]")[1]


def test_segment_command_never_uses_drawtext(tmp_path: Path):
    """这台机器的静态 ffmpeg 没编 libfreetype —— drawtext 一律不能用。"""
    clip = _clip(tmp_path / "a.mp4", "video", duration=2.0)
    cmd = segment_command(clip, tmp_path / "s.mp4", VlogSpec())
    assert not any("drawtext" in part for part in cmd)
