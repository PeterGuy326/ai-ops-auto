"""素材库选片测试 — 核心是「按拍摄时间分组，不按上传时间」。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from ai_ops.materials.library import day_volumes, missing_files, to_clip
from ai_ops.materials.state import MaterialState


def _ts(*args) -> int:
    return int(datetime(*args, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def state(tmp_path: Path) -> MaterialState:
    st = MaterialState.load(tmp_path / "state.json")
    # 三天的照片，但**全在同一天上传**（手机晚上一次性备份的场景）
    upload_day = _ts(2024, 5, 4, 22, 0)
    fixtures = [
        ("1", "2024-05-01 09:00", "exif"),
        ("2", "2024-05-01 18:00", "exif"),
        ("3", "2024-05-02 10:00", "ffmpeg"),
        ("4", "2024-05-03 07:30", "exif"),
        ("5", None, "none"),  # 探测失败 → 只能按上传时间兜底
    ]
    for fs_id, when, source in fixtures:
        path = tmp_path / f"{fs_id}.jpg"
        path.write_bytes(b"x")
        st.records[fs_id] = {
            "local_path": str(path),
            "kind": "video" if fs_id == "3" else "image",
            "taken_at": int(
                datetime.strptime(when, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()
            )
            if when
            else None,
            "taken_at_source": source,
            "uploaded_at": upload_day,
            "width": 1080,
            "height": 1920,
            "duration_seconds": 12.0 if fs_id == "3" else None,
            "path": f"/ai-ops-auto/inbox/photos/{fs_id}.jpg",
        }
    return st


def test_groups_by_taken_at_not_upload_time(state):
    volumes = day_volumes(state)
    days = [v.day for v in volumes]
    # 按上传时间分就只剩一天（5-04）
    assert date(2024, 5, 1) in days
    assert date(2024, 5, 2) in days
    assert date(2024, 5, 3) in days


def test_fallback_count_is_reported(state):
    volumes = {v.day: v for v in day_volumes(state)}
    # fs_id=5 没有拍摄时间，按上传时间(5-04)兜底 → 单独成卷且标 fallback
    assert volumes[date(2024, 5, 4)].fallback_count == 1
    assert volumes[date(2024, 5, 1)].fallback_count == 0


def test_exif_only_excludes_fallback(state):
    volumes = day_volumes(state, exif_only=True)
    assert all(v.fallback_count == 0 for v in volumes)
    assert date(2024, 5, 4) not in [v.day for v in volumes]


def test_pick_single_day(state):
    vols = day_volumes(state, on=date(2024, 5, 1))
    assert len(vols) == 1
    assert [c.fs_id for c in vols[0].clips] == [
        "/ai-ops-auto/inbox/photos/1.jpg",
        "/ai-ops-auto/inbox/photos/2.jpg",
    ]


def test_days_window_keeps_latest(state):
    vols = day_volumes(state, days=2)
    assert [v.day for v in vols] == [date(2024, 5, 3), date(2024, 5, 4)]


def test_limit_per_day(state):
    vols = day_volumes(state, on=date(2024, 5, 1), limit_per_day=1)
    assert len(vols[0].clips) == 1


def test_portrait_and_duration(state):
    clip = to_clip(state.records["3"])
    assert clip.kind == "video"
    assert clip.duration_seconds == 12.0
    assert clip.is_portrait is True


def test_missing_files_detected(state):
    Path(state.records["2"]["local_path"]).unlink()
    missing = missing_files(state)
    assert [m["fs_id"] for m in missing] == ["2"]


def test_record_without_any_time_is_skipped(tmp_path: Path):
    st = MaterialState.load(tmp_path / "s.json")
    st.records["9"] = {"local_path": str(tmp_path / "9.jpg"), "kind": "image"}
    assert day_volumes(st) == []
