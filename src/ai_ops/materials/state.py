"""素材同步的本地状态：已见 fs_id、每条素材的落盘记录、频控窗口。

为什么需要它：开放平台的 `imagelist` / `videolist` **没有时间范围过滤参数**
（SOP §2.1），所以「增量」只能靠本地记住见过的 `fs_id`。这份状态丢了，
下次同步会把网盘整个相册重新拉一遍——所以它必须原子落盘。

写盘纪律：
- 只写本机 `data/materials/.state/`，不提交（`data/` 已在 .gitignore）。
- `save()` 走 temp + `os.replace`，断电不会留下半截 JSON。
- **不存在的 key 不等于空**：读失败（文件损坏）直接抛错，不静默重置——
  静默重置等价于「全部重新下载」，会烧掉 10 次/小时 的配额。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STATE_VERSION = 1


@dataclass
class MaterialState:
    path: Path
    seen_fs_ids: set[str] = field(default_factory=set)
    records: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 频控命中后，本轮不再做任何请求；由 CLI 记录时间窗，下一轮自动过期。
    rate_limited_until: float | None = None

    @classmethod
    def load(cls, path: Path) -> "MaterialState":
        if not path.exists():
            return cls(path=path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        version = raw.get("version")
        if version != STATE_VERSION:
            raise ValueError(
                f"unsupported materials state version {version!r} at {path}; "
                "refusing to silently reset (would re-download the whole library)"
            )
        return cls(
            path=path,
            seen_fs_ids=set(raw.get("seen_fs_ids") or []),
            records=dict(raw.get("records") or {}),
            rate_limited_until=raw.get("rate_limited_until"),
        )

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": STATE_VERSION,
            "seen_fs_ids": sorted(self.seen_fs_ids),
            "records": self.records,
            "rate_limited_until": self.rate_limited_until,
        }
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, prefix=".state-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=1, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    # ---------- 写入 ----------

    def mark_seen(self, fs_ids: list[str]) -> None:
        self.seen_fs_ids.update(fs_ids)

    def mark_synced(
        self,
        fs_id: str,
        *,
        path: str,
        size: int,
        ctime: int,
        kind: str,
        local_path: str,
        mtime: int | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        self.seen_fs_ids.add(fs_id)
        self.records[fs_id] = {
            "path": path,
            "size": size,
            "ctime": ctime,
            "mtime": mtime,
            "width": width,
            "height": height,
            "kind": kind,
            "local_path": local_path,
            "source": "baidu_pan",
        }

    def mark_rate_limited(self, until: float) -> None:
        self.rate_limited_until = until

    def consume_reset_window(self, *, now: float | None = None) -> bool:
        """上一轮被频控挡住了吗？挡着就返回 True（调用方据此跳过本轮）。"""

        if self.rate_limited_until is None:
            return False
        current = now if now is not None else _now()
        return current < self.rate_limited_until

    def clear_rate_limit(self) -> None:
        self.rate_limited_until = None


def _now() -> float:
    import time

    return time.time()
