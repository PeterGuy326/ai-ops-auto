"""Read the downloaded-materials registry maintained by materials sync."""

from pathlib import Path

from ...materials.library import to_clip
from ...materials.state import MaterialState
from ...personal_im.store import timestamp


def collect(data_dir: Path, since: str = "", until: str = "~") -> list[dict]:
    root = (data_dir / "materials").resolve()
    state = MaterialState.load(root / ".state" / "state.json")
    rows = []
    for fs_id, entry in state.records.items():
        if entry.get("source") not in {None, "baidu_pan"} or not entry.get("path"):
            continue
        clip = to_clip(entry)
        if not clip:
            continue
        path = clip.local_path.resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        occurred_at = timestamp(clip.taken_at)
        if since <= occurred_at < until:
            rows.append({
                "id": str(fs_id), "source": "baidu_pan", "origin": entry["path"],
                "local_path": path.relative_to(root).as_posix(), "kind": clip.kind,
                "occurred_at": occurred_at, "time_source": clip.time_source,
                "captured_at": entry.get("uploaded_at"), "capture_steps": 0,
            })
    return rows
