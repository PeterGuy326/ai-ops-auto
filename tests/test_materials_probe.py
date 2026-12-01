"""媒体探测单测 — 解析层用真字节构造，不依赖 ffmpeg 参数。

重点防范的错：
  - 把「上传时间」(server_ctime) 当拍摄时间
  - 探测失败时用 0 / 空串冒充，导致下游把 1970 年当拍摄时间
  - 坏 EXIF 让整批同步崩掉
"""

from __future__ import annotations

import struct
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ai_ops.materials import probe as probe_mod
from ai_ops.materials.probe import (
    MediaInfo,
    parse_ffmpeg_stderr,
    probe_image,
    read_jpeg_exif,
)

FFMPEG_STDERR = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.mp4':
  Metadata:
    major_brand     : mp42
    creation_time   : 2024-05-01T10:00:00.000000Z
  Duration: 00:01:23.50, start: 0.000000, bitrate: 1220 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 1920x1080, 2000 kb/s, 30 fps
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, mono
At least one output file must be specified
"""


def test_parses_duration_size_and_creation_time():
    info = parse_ffmpeg_stderr(FFMPEG_STDERR)
    assert info.duration_seconds == pytest.approx(83.5)
    assert (info.width, info.height) == (1920, 1080)
    assert info.taken_at == datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc)
    assert info.taken_at_source == "ffmpeg"
    assert info.is_portrait is False


def test_low_resolution_does_not_lose_size_to_codec_numbers():
    """pix_fmt 里的数字不能抢走 1920x1080 的匹配（正则要锚在 'Video:' 之后）。"""
    stderr = "  Stream #0:0: Video: h264 (High), yuv420p(progressive), 1080x1920, 30 fps"
    info = parse_ffmpeg_stderr(stderr)
    assert (info.width, info.height) == (1080, 1920)
    assert info.is_portrait is True


def test_missing_fields_stay_none_not_zero():
    info = parse_ffmpeg_stderr("Input #0, mov, from 'x'")
    assert info.duration_seconds is None
    assert info.width is None
    assert info.taken_at is None
    assert info.taken_at_source == "none"


def test_portrait_unknown_when_size_missing():
    assert MediaInfo().is_portrait is None


# ============== 构造一个最小 JPEG + EXIF ==============


def _build_exif_jpeg(datetime_original: str, orientation: int, endian: str = "<") -> bytes:
    """手搓最小 TIFF/EXIF：IFD0 = {Orientation, DateTime, ExifIFDPointer}，ExifIFD = {DateTimeOriginal}。

    分成「只含 inline 值的 IFD0 骨架」和「放在后面的数据区」两段，指针一律
    相对 TIFF 头计算，避免边写边回填把偏移算乱。
    """

    inline = endian + "H"  # TIFF: byteorder + 42
    # TIFF 头固定 8 字节：byteorder(2) + 42(2) + IFD0 偏移(4)
    header = (
        (b"II" if endian == "<" else b"MM") + struct.pack(inline, 42) + struct.pack(endian + "I", 8)
    )
    u32 = endian + "I"
    u16 = endian + "H"

    taken = datetime_original.encode("ascii") + b"\x00"
    exif_value = taken.ljust(4, b"\x00")
    exif_inline = len(taken) <= 4

    # 布局：[header 8][IFD0][exifIFD][extra data]
    ifd0_size = 2 + 3 * 12 + 4
    exif_ifd_size = 2 + 1 * 12 + 4
    ifd0_off = 8
    exif_ifd_off = ifd0_off + ifd0_size
    data_off = exif_ifd_off + exif_ifd_size

    extra = b""
    # 只有 ExifIFD 的字符串可能超 4 字节，需要放进数据区
    exif_entry_value = exif_value
    exif_extra_off = data_off
    if exif_inline:
        extra = taken  # DateTime(0x0132) 和 DateTimeOriginal 共用这一份
        dt_entry_off = data_off
    else:
        extra = taken
        dt_entry_off = data_off

    ifd0 = struct.pack(u16, 3)
    ifd0 += struct.pack(endian + "HHI", 0x0112, 3, 1) + struct.pack(u16, orientation).ljust(
        4, b"\x00"
    )
    ifd0 += struct.pack(endian + "HHI", 0x0132, 2, len(taken)) + struct.pack(u32, dt_entry_off)
    ifd0 += struct.pack(endian + "HHI", 0x8769, 4, 1) + struct.pack(u32, exif_ifd_off)
    ifd0 += struct.pack(u32, 0)
    assert len(ifd0) == ifd0_size

    exif_ifd = struct.pack(u16, 1)
    if exif_inline:
        exif_ifd += struct.pack(endian + "HHI", 0x9003, 2, len(taken)) + exif_entry_value
    else:
        exif_ifd += struct.pack(endian + "HHI", 0x9003, 2, len(taken)) + struct.pack(
            u32, exif_extra_off
        )
    exif_ifd += struct.pack(u32, 0)

    tiff = header + ifd0 + exif_ifd + extra
    app1 = b"Exif\x00\x00" + tiff
    return b"\xff\xd8" + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9"


def test_jpeg_exif_datetime_original_and_orientation(tmp_path: Path):
    path = tmp_path / "a.jpg"
    path.write_bytes(_build_exif_jpeg("2024:05:01 10:00:00", 6))
    info = read_jpeg_exif(path)
    assert info.taken_at == datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc)
    assert info.taken_at_source == "exif"
    assert info.orientation == 6


def test_jpeg_without_exif_falls_back_to_mtime_and_says_so(tmp_path: Path):
    path = tmp_path / "shot.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    info = probe_image(path)
    assert info.taken_at_source == "mtime"
    assert info.taken_at is not None


def test_corrupt_exif_does_not_raise(tmp_path: Path):
    path = tmp_path / "broken.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe1\x00\x20Exif\x00\x00II*\x00\xff\xff\xff\xff")
    info = read_jpeg_exif(path)
    assert info.taken_at is None


def test_big_endian_exif(tmp_path: Path):
    path = tmp_path / "be.jpg"
    path.write_bytes(_build_exif_jpeg("2023:12:25 08:30:00", 1, endian=">"))
    info = read_jpeg_exif(path)
    assert info.taken_at == datetime(2023, 12, 25, 8, 30, tzinfo=timezone.utc)


def test_probe_video_uses_ffmpeg_stderr(tmp_path: Path, monkeypatch):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"fake")

    class _Proc:
        stdout = b""
        stderr = FFMPEG_STDERR.encode()

    monkeypatch.setattr(probe_mod.subprocess, "run", lambda *a, **k: _Proc())
    info = probe_mod.probe_video(path)
    assert info.duration_seconds == pytest.approx(83.5)
    assert info.is_portrait is False


def test_probe_video_falls_back_when_ffmpeg_missing(tmp_path: Path, monkeypatch):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"fake")

    def boom(*_a, **_k):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(probe_mod.subprocess, "run", boom)
    info = probe_mod.probe_video(path)
    assert info.taken_at is None and info.duration_seconds is None


def test_jpeg_size_is_read_from_sof(tmp_path: Path):
    """照片不走 ffmpeg 解码，宽高必须自己从 SOFn 段读——否则判不出竖拍。"""
    import subprocess as _sp

    ff = __import__("shutil").which("ffmpeg")
    if ff is None:
        pytest.skip("需要 ffmpeg 生成样图")
    for w, h in ((1920, 1080), (1080, 1920)):
        path = tmp_path / f"{w}x{h}.jpg"
        _sp.run(
            [
                ff,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"testsrc=size={w}x{h}:duration=1",
                "-frames:v",
                "1",
                str(path),
            ],
            check=True,
            capture_output=True,
        )
        assert probe_mod.read_jpeg_size(path) == (w, h)
        info = probe_image(path)
        assert (info.width, info.height) == (w, h)
        assert info.is_portrait is (h > w)


def test_read_jpeg_size_on_non_jpeg(tmp_path: Path):
    path = tmp_path / "x.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    assert probe_mod.read_jpeg_size(path) is None


def _inject_exif(jpeg: bytes, datetime_original: str, orientation: int) -> bytes:
    """把构造的 EXIF 作为 APP1 段塞进一张真 JPEG（保留它原有的 SOF 宽高）。"""

    fixture = _build_exif_jpeg(datetime_original, orientation)
    app1 = fixture[2 : 2 + 2 + struct.unpack_from(">H", fixture, 4)[0]]
    return jpeg[:2] + app1 + jpeg[2:]


def test_exif_taken_at_also_reports_size(tmp_path: Path):
    """有 EXIF 的分支也必须带宽高——竖拍照片靠它判断，漏了整卷方向就错。"""
    import subprocess as _sp

    ff = __import__("shutil").which("ffmpeg")
    if ff is None:
        pytest.skip("需要 ffmpeg")
    path = tmp_path / "v.jpg"
    _sp.run(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=1080x1920:duration=1",
            "-frames:v",
            "1",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    path.write_bytes(_inject_exif(path.read_bytes(), "2024:05:01 14:30:00", 6))

    info = probe_image(path)
    assert info.taken_at_source == "exif"
    assert info.taken_at == datetime(2024, 5, 1, 14, 30, tzinfo=timezone.utc)
    assert (info.width, info.height) == (1080, 1920)
    assert info.is_portrait is True
