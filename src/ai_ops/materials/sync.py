"""一次同步的编排：按目录拉增量 → 去重 → 下载 → 登记素材库。

契约（SOP §4 / §5）：
1. **增量 = fs_id 去重**。列表接口没有时间过滤参数，别指望 `stime`。
2. **目录隔离**：某个目录越权（20011）只记失败，继续下一个目录。
3. **频控即停**：20012 / 31034 立刻停本轮，已列出的条目**不标已见**，下轮重来。
4. **大小即校验**：列表 md5 是云端哈希，下载完只能比 `size`；对不上进 `_quarantine/`。
5. **断点续传**：下载先进 `_staging/<fs_id>.part`，本地已有部分就接着下。
6. **只读**：这里只调用 list / dlink / download，没有任何写网盘的动作。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from . import probe as probe_mod
from .baidu_pan import BaiduPanError, RateLimited, RemoteFile
from .state import MaterialState

logger = logging.getLogger(__name__)

# 频控窗口：未上线审核 10 次/小时 → 命中一次至少歇 10 分钟再试，避免把自己打进黑名单。
RATE_LIMIT_BACKOFF_SECONDS = 600


class PanClient(Protocol):
    def list_images(self, path: str, **kwargs) -> list[RemoteFile]: ...
    def list_videos(self, path: str, **kwargs) -> list[RemoteFile]: ...
    def get_dlink(self, path: str) -> str: ...
    def download(self, dlink: str, target: Path, *, offset: int = 0): ...


# 本地素材区的三层（网盘只往 INBOX 落，绝不碰另两层）。
INBOX = "inbox"
WORKSPACE = "workspace"
ARCHIVE = "archive"
RESERVED_DIRS = ("_staging", "_quarantine", ".state")

# 网盘的「干净空间」根目录。所有同步目录都必须落在它下面。
DEFAULT_MATERIAL_ROOT = "/ai-ops-auto"


@dataclass(frozen=True)
class SyncConfig:
    source_dirs: list[str]
    materials_dir: Path
    download_workers: int = 2
    material_root: str = DEFAULT_MATERIAL_ROOT

    def __post_init__(self) -> None:
        if not self.source_dirs:
            raise ValueError("source_dirs must not be empty (refusing to scan the whole disk)")
        root = self.material_root.rstrip("/") or "/"
        for directory in self.source_dirs:
            if not directory.startswith("/"):
                raise ValueError(f"source dir must be an absolute netdisk path: {directory!r}")
            # 干净空间的硬保证：不允许把网盘根目录 / 个人文件目录整个拉进来。
            # 只认 /ai-ops-auto 及其子目录；/DCIM、/ 这类会在授权层就撞 20011。
            if root != "/" and not (directory == root or directory.startswith(root + "/")):
                raise ValueError(
                    f"source dir {directory!r} is outside the material root {root!r}; "
                    "only subdirectories of the dedicated material tree may be synced"
                )

    @property
    def inbox(self) -> Path:
        return self.materials_dir / INBOX


@dataclass
class SyncRecord:
    fs_id: str
    path: str
    local_path: str
    kind: str
    size: int


@dataclass
class SyncReport:
    added: int = 0
    skipped: int = 0
    failed: int = 0
    stopped_early: bool = False
    downloaded: list[str] = field(default_factory=list)
    records: list[SyncRecord] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "added": self.added,
            "skipped": self.skipped,
            "failed": self.failed,
            "stopped_early": self.stopped_early,
            "downloaded": self.downloaded,
            "failures": self.failures,
        }


def month_bucket(ctime: int) -> str:
    if ctime <= 0:
        return "unknown"
    return datetime.fromtimestamp(ctime, tz=timezone.utc).strftime("%Y-%m")


def _staging_path(materials_dir: Path, fs_id: str) -> Path:
    # 用定长左补零：目录名长度一致，ls 时按 fs_id 自然排序，且不会有超长/特殊名字
    return materials_dir / "_staging" / f"{int(fs_id):020d}.part"


def _quarantine(materials_dir: Path, fs_id: str) -> Path:
    return materials_dir / "_quarantine" / f"{int(fs_id):020d}.part"


def _final_path(materials_dir: Path, file: RemoteFile, kind: str) -> Path:
    """网盘素材只落 inbox/，按上传月份分桶、按 fs_id 分目录，原名保留。"""

    name = file.filename or f"{file.fs_id}.bin"
    return (
        materials_dir / INBOX / month_bucket(file.server_ctime) / f"{int(file.fs_id):010d}" / name
    )


def sync_materials(
    *,
    client: PanClient,
    state: MaterialState,
    config: SyncConfig,
    now: float | None = None,
) -> SyncReport:
    report = SyncReport()

    if state.consume_reset_window(now=now):
        logger.info("materials: previous round hit rate limit, skipping this round")
        report.stopped_early = True
        return report

    for directory in config.source_dirs:
        try:
            files = list(client.list_images(directory)) + list(client.list_videos(directory))
        except RateLimited as exc:
            _record_rate_limit(state, report, exc, "list", directory)
            return report
        except BaiduPanError as exc:
            # 目录越权 / 路径不存在：记下来继续下一个目录，不整体中断
            report.failed += 1
            report.failures.append(f"list {directory}: errno={exc.errno} {exc}")
            continue

        for file in files:
            if file.fs_id in state.seen_fs_ids:
                report.skipped += 1
                continue
            kind = _kind_of(file, directory, client)
            try:
                record = _fetch_one(client, state, config, file, kind, report)
            except RateLimited as exc:
                _record_rate_limit(state, report, exc, "download", file.path)
                return report
            except Exception as exc:  # noqa: BLE001 - 单文件失败不能带走整轮
                report.failed += 1
                report.failures.append(f"download {file.path}: {exc}")
                logger.warning("materials: download failed for %s: %s", file.path, exc)
                continue
            if record is not None:
                report.added += 1
                report.records.append(record)
                report.downloaded.append(record.local_path)

    state.save()
    return report


def _kind_of(file: RemoteFile, directory: str, client: PanClient) -> str:
    # 列表是按接口分开拉的，但两个目录都返回同一个 RemoteFile；用扩展名兜底最稳。
    suffix = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    return "video" if suffix in _VIDEO_SUFFIXES else "image"


_VIDEO_SUFFIXES = {
    "mp4",
    "mov",
    "m4v",
    "avi",
    "mkv",
    "wmv",
    "flv",
    "webm",
    "3gp",
    "mts",
    "m2ts",
    "insv",
}


def _fetch_one(
    client: PanClient,
    state: MaterialState,
    config: SyncConfig,
    file: RemoteFile,
    kind: str,
    report: SyncReport,
) -> SyncRecord | None:
    staging = _staging_path(config.materials_dir, file.fs_id)
    offset = staging.stat().st_size if staging.exists() else 0
    if file.size and offset > file.size:
        staging.unlink()  # 本地残留比远端还大，说明列表变了，重下
        offset = 0

    dlink = client.get_dlink(file.path)
    result = client.download(dlink, staging, offset=offset)
    total = offset + result.bytes_written

    if file.size and total != file.size:
        quarantine = _quarantine(config.materials_dir, file.fs_id)
        quarantine.parent.mkdir(parents=True, exist_ok=True)
        staging.replace(quarantine)
        report.failed += 1
        report.failures.append(
            f"size mismatch {file.path}: expected {file.size} got {total} (quarantined)"
        )
        return None

    final = _final_path(config.materials_dir, file, kind)
    final.parent.mkdir(parents=True, exist_ok=True)
    staging.replace(final)

    state.mark_synced(
        file.fs_id,
        path=file.path,
        size=file.size,
        ctime=file.server_ctime,
        mtime=file.server_mtime,
        kind=kind,
        local_path=str(final),
        width=file.width,
        height=file.height,
    )
    _record_probe(state, file.fs_id, final, kind)
    return SyncRecord(
        fs_id=file.fs_id, path=file.path, local_path=str(final), kind=kind, size=file.size
    )


def _record_probe(state: MaterialState, fs_id: str, local_path: Path, kind: str) -> None:
    """下载完立刻探测拍摄时间 / 时长 / 宽高。

    探测失败**不影响同步成功**：文件已经在盘上了，少一个字段不该让整轮报错。
    但必须记下 `taken_at_source=none`，下游据此决定要不要用上传时间兜底，
    而不是把「上传时间」当成「拍摄时间」默认值。
    """

    try:
        info = probe_mod.probe(local_path, kind=kind)
    except Exception as exc:  # noqa: BLE001 - 探测永远不能让同步失败
        logger.warning("materials: probe failed for %s: %s", local_path, exc)
        state.mark_probed(fs_id, taken_at=None, taken_at_source="none")
        return
    state.mark_probed(
        fs_id,
        taken_at=int(info.taken_at.timestamp()) if info.taken_at else None,
        taken_at_source=info.taken_at_source or "none",
        duration_seconds=info.duration_seconds,
        width=info.width,
        height=info.height,
        orientation=info.orientation,
    )


def _record_rate_limit(
    state: MaterialState, report: SyncReport, exc: RateLimited, where: str, target: str
) -> None:
    import time

    state.mark_rate_limited(time.time() + RATE_LIMIT_BACKOFF_SECONDS)
    state.save()
    report.stopped_early = True
    report.failed += 1
    report.failures.append(f"rate limited during {where} {target}: errno={exc.errno}")
    logger.warning("materials: rate limited (%s %s); stopping this round", where, target)
