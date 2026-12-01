"""本地媒体探测：拍摄时间、时长、宽高、方向。

为什么必须本地做：百度网盘列表接口**不返回 EXIF / 宽高 / 时长**（SOP §2.1），
`server_ctime` 是「上传到网盘的时间」，不是「拍下那张照片的时间」。拿上传时间
当拍摄时间，一晚上的照片会全挤在备份那一刻，做不出「一天一卷」的 vlog。

这台机器**只有 ffmpeg，没有 ffprobe**（静态构建里不含）。所以这里用
`ffmpeg -i <file>` 读 stderr 里的元信息——ffmpeg 无论读成功还是失败都会把
Duration / Stream / creation_time 打到 stderr，解析这部分即可，不依赖返回值。

EXIF 用纯 Python 解析（不做 pip 依赖）：只读 JPEG 的 APP1/Exif 段，取
DateTimeOriginal 和 Orientation 两个字段。手机原图里这两个最有用。
"""

from __future__ import annotations

import logging
import re
import struct
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_FFMPEG = "ffmpeg"
PROBE_TIMEOUT_SECONDS = 30

# ffmpeg stderr 里的 Duration: 00:00:02.00  /  Stream ... 1920x1080
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_SIZE_RE = re.compile(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})")
_CREATION_TIME_RE = re.compile(r"creation_time\s*:\s*(\S+)")


@dataclass(frozen=True)
class MediaInfo:
    """探测结果。拿不到的字段是 None，绝不用 0 / 空串冒充。"""

    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    taken_at: datetime | None = None
    taken_at_source: str = ""  # exif / ffmpeg / none
    orientation: int | None = None

    @property
    def is_portrait(self) -> bool | None:
        if self.width is None or self.height is None:
            return None
        return self.height > self.width


def _parse_ffmpeg_ts(value: str) -> datetime | None:
    try:
        return datetime.strptime(value.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S.%f%z")
    except ValueError:
        try:
            return datetime.strptime(value.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            return None


def parse_ffmpeg_stderr(stderr: str) -> MediaInfo:
    """把 `ffmpeg -i` 的 stderr 翻成 MediaInfo。纯函数，方便测。"""

    duration = None
    match = _DURATION_RE.search(stderr)
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    width = height = None
    size = _VIDEO_SIZE_RE.search(stderr)
    if size:
        width, height = int(size.group(1)), int(size.group(2))

    taken_at = None
    created = _CREATION_TIME_RE.search(stderr)
    if created:
        taken_at = _parse_ffmpeg_ts(created.group(1))

    return MediaInfo(
        duration_seconds=duration,
        width=width,
        height=height,
        taken_at=taken_at,
        taken_at_source="ffmpeg" if taken_at else "none",
    )


# ============== JPEG EXIF ==============

# TAG -> 我们要的字段
_EXIF_DATETIME_ORIGINAL = 0x9003
_EXIF_DATETIME = 0x0132
_EXIF_ORIENTATION = 0x0112


def _read_ifd(data: bytes, offset: int, endian: str, want: set[int]) -> dict[int, object]:
    """读一个 IFD 里我们关心的 tag。越界一律当没有——坏图不能把整批同步带崩。"""

    out: dict[int, object] = {}
    try:
        (count,) = struct.unpack_from(endian + "H", data, offset)
        for index in range(count):
            entry = offset + 2 + index * 12
            tag, fmt, _components = struct.unpack_from(endian + "HHI", data, entry)
            if tag not in want:
                continue
            if fmt == 2:  # ASCII
                (length,) = struct.unpack_from(endian + "I", data, entry + 4)
                if length <= 4:
                    raw = data[entry + 8 : entry + 8 + length]
                else:
                    (pointer,) = struct.unpack_from(endian + "I", data, entry + 8)
                    raw = data[pointer : pointer + length]
                out[tag] = raw.split(b"\x00", 1)[0].decode("ascii", "ignore")
            elif fmt == 3:  # SHORT
                (value,) = struct.unpack_from(endian + "H", data, entry + 8)
                out[tag] = value
    except struct.error:
        return out
    return out


def read_jpeg_exif(path: Path) -> MediaInfo:
    """读 JPEG 的 APP1/Exif：DateTimeOriginal（子 IFD）→ DateTime → orientation。"""

    try:
        data = path.read_bytes()
    except OSError:
        return MediaInfo()
    if not data.startswith(b"\xff\xd8"):
        return MediaInfo()

    pos = 2
    exif = None
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            break
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        (length,) = struct.unpack_from(">H", data, pos + 2)
        if marker == 0xE1 and data[pos + 4 : pos + 10] == b"Exif\x00\x00":
            # 段长 length 含它自己那 2 字节：段尾 = pos + 2 + length。
            exif = data[pos + 10 : pos + 2 + length]
            break
        if marker == 0xDA:  # 到图像数据了，没有 EXIF
            break
        pos += 2 + length
    if not exif or len(exif) < 8:
        return MediaInfo()

    endian = {b"II": "<", b"MM": ">"}.get(exif[:2])
    if endian is None:
        return MediaInfo()

    try:
        (ifd0_offset,) = struct.unpack_from(endian + "I", exif, 4)
    except struct.error:
        return MediaInfo()

    ifd0 = _read_ifd(exif, ifd0_offset, endian, {_EXIF_DATETIME, _EXIF_ORIENTATION, 0x8769})
    orientation = ifd0.get(_EXIF_ORIENTATION)
    taken = None

    exif_ifd_offset = ifd0.get(0x8769)
    if isinstance(exif_ifd_offset, int):
        sub = _read_ifd(exif, exif_ifd_offset, endian, {_EXIF_DATETIME_ORIGINAL})
        taken = sub.get(_EXIF_DATETIME_ORIGINAL) or ifd0.get(_EXIF_DATETIME)
    else:
        taken = ifd0.get(_EXIF_DATETIME)

    taken_at = None
    if isinstance(taken, str):
        try:
            taken_at = datetime.strptime(taken.strip(), "%Y:%m:%d %H:%M:%S").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            taken_at = None

    return MediaInfo(
        taken_at=taken_at,
        taken_at_source="exif" if taken_at else "none",
        orientation=orientation if isinstance(orientation, int) else None,
    )


# ============== 入口 ==============


_JPEG_SOF_MARKERS = {
    0xC0,
    0xC1,
    0xC2,
    0xC3,
    0xC5,
    0xC6,
    0xC7,
    0xC9,
    0xCA,
    0xCB,
    0xCD,
    0xCE,
    0xCF,
}


def read_jpeg_size(path: Path) -> tuple[int, int] | None:
    """从 SOFn 段读 JPEG 宽高（像素 = width x height）。

    照片不经过 ffmpeg 解码，所以宽高只能自己从字节里读；拿不到就返回 None，
    不能默认成 0x0 —— 下游会用它判断「竖拍 / 横拍」。
    """

    try:
        data = path.read_bytes()
    except OSError:
        return None
    if not data.startswith(b"\xff\xd8"):
        return None
    pos = 2
    while pos + 9 <= len(data):
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker == 0xDA:
            return None
        (length,) = struct.unpack_from(">H", data, pos + 2)
        if marker in _JPEG_SOF_MARKERS:
            height, width = struct.unpack_from(">HH", data, pos + 5)
            return (width, height) if width and height else None
        pos += 2 + length
    return None


def probe_image(path: Path) -> MediaInfo:
    exif = read_jpeg_exif(path)
    size = read_jpeg_size(path)
    width, height = size if size else (None, None)

    taken_at = exif.taken_at
    source = exif.taken_at_source
    if taken_at is None:
        # 没有 EXIF（截图、导出图）时用文件 mtime 兜底，但**标明来源**，
        # 免得下游把「复制时间」当成「拍摄时间」当真。
        try:
            taken_at = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            source = "mtime"
        except OSError:
            taken_at, source = None, "none"

    return MediaInfo(
        width=width,
        height=height,
        taken_at=taken_at,
        taken_at_source=source,
        orientation=exif.orientation,
    )


def probe_video(path: Path, *, ffmpeg: str = DEFAULT_FFMPEG) -> MediaInfo:
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("probe: %s unreadable (%s)", path, exc)
        return MediaInfo()
    # ffmpeg 读一个能认的文件时退出码是 1（因为没给输出），元信息在 stderr。
    info = parse_ffmpeg_stderr(proc.stderr.decode("utf-8", "replace"))
    if info.taken_at is None:
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        except OSError:
            return info
        return MediaInfo(
            duration_seconds=info.duration_seconds,
            width=info.width,
            height=info.height,
            taken_at=mtime,
            taken_at_source="mtime",
        )
    return info


def probe(path: Path, *, kind: str, ffmpeg: str = DEFAULT_FFMPEG) -> MediaInfo:
    return probe_video(path, ffmpeg=ffmpeg) if kind == "video" else probe_image(path)
