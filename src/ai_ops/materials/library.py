"""素材库查询：按拍摄日 / 类型 / 时长挑片，给剪辑用。

这一层是「网盘同步」和「vlog 剪辑」的接缝。剪辑只从 inbox 里按**拍摄时间**选片，
不按上传时间——手机备份经常是晚上一次性同步一天的照片，按上传时间分组会把
整个星期的素材全挤在同一卷里。

时间取值优先级（record 里已经算好）：
  1. `taken_at`（EXIF / 视频 creation_time）——真拍摄时间
  2. `uploaded_at`（网盘 server_ctime）——**兜底，且明确告诉调用方这是兜底**
排片时把两者分开统计，剪辑报告里能看出「这一卷有几张是按上传时间凑的」。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .state import MaterialState


@dataclass(frozen=True)
class Clip:
    fs_id: str
    local_path: Path
    kind: str
    taken_at: datetime
    time_source: str  # exif / ffmpeg / mtime / uploaded
    duration_seconds: float | None
    width: int | None
    height: int | None
    orientation: int | None

    @property
    def day(self) -> date:
        return self.taken_at.astimezone(timezone.utc).date()

    @property
    def is_portrait(self) -> bool | None:
        if self.width is None or self.height is None:
            return None
        return self.height > self.width


def _to_dt(ts: Any) -> datetime | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def to_clip(record: dict[str, Any]) -> Clip | None:
    taken = _to_dt(record.get("taken_at"))
    source = str(record.get("taken_at_source") or "none")
    if taken is None:
        taken = _to_dt(record.get("uploaded_at"))
        source = "uploaded"
    local = record.get("local_path")
    if taken is None or not local:
        return None
    return Clip(
        fs_id=str(record.get("path", "")),
        local_path=Path(str(local)),
        kind=str(record.get("kind") or "image"),
        taken_at=taken,
        time_source=source,
        duration_seconds=record.get("duration_seconds"),
        width=record.get("width"),
        height=record.get("height"),
        orientation=record.get("orientation"),
    )


@dataclass
class DaySelection:
    day: date
    clips: list[Clip]
    fallback_count: int = 0  # 按上传时间凑进来的张数

    @property
    def total_seconds(self) -> float:
        return sum(c.duration_seconds or 0.0 for c in self.clips)

    def as_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(),
            "count": len(self.clips),
            "fallback_count": self.fallback_count,
            "kinds": {
                "image": sum(1 for c in self.clips if c.kind == "image"),
                "video": sum(1 for c in self.clips if c.kind == "video"),
            },
        }


def day_volumes(
    state: MaterialState,
    *,
    on: date | None = None,
    days: int | None = None,
    limit_per_day: int | None = None,
    exif_only: bool = False,
) -> list[DaySelection]:
    """按拍摄日把素材分成若干「卷」，按天升序。

    - `on`：只要这一天
    - `days`：最近 N 天（和 on 二选一）
    - `limit_per_day`：每天最多取几段（跳过素材过密的日子）
    - `exif_only`：只要真拍摄时间（EXIF / creation_time），排除按上传时间兜底的
    """

    clips: list[Clip] = []
    for record in state.records.values():
        clip = to_clip(record)
        if clip is None:
            continue
        if exif_only and clip.time_source in {"uploaded", "mtime", "none"}:
            continue
        clips.append(clip)

    buckets: dict[date, list[Clip]] = {}
    for clip in clips:
        buckets.setdefault(clip.day, []).append(clip)

    if on is not None:
        chosen = [on] if on in buckets else []
    else:
        chosen = sorted(buckets)
        if days is not None:
            chosen = chosen[-days:]

    out: list[DaySelection] = []
    for day in chosen:
        items = sorted(buckets[day], key=lambda c: (c.taken_at, c.local_path.name))
        fallback = sum(1 for c in items if c.time_source in {"uploaded", "mtime", "none"})
        if limit_per_day is not None:
            items = items[:limit_per_day]
        out.append(DaySelection(day=day, clips=items, fallback_count=fallback))
    return out


def missing_files(state: MaterialState) -> list[dict[str, Any]]:
    """记录还在但文件没了（被手动删 / 移动）——剪之前必须先知道。"""

    missing = []
    for fs_id, record in state.records.items():
        local = record.get("local_path")
        if local and not Path(str(local)).exists():
            missing.append({"fs_id": fs_id, "local_path": local, "path": record.get("path")})
    return missing
