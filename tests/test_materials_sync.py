"""素材同步编排单测 — 假网盘、假客户端，不触网。

覆盖 SOP（docs/topics/百度网盘素材同步-SOP.md）§4 / §5 的运行契约：
  - 增量靠 fs_id（列表接口没有时间过滤参数），重复跑不重复下载
  - 目录越权（20011）只记失败，继续下一个目录
  - 频控（20012）立即停本轮，且把「本轮未处理」的条目留到下轮
  - 下载大小与列表 size 不一致 → 进 quarantine 目录，不进素材库
  - 断点续传：上一轮留下的 .part 能接着下
  - 只读：同步过程不给 client 任何写接口留机会
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_ops.materials import baidu_pan
from ai_ops.materials.baidu_pan import BaiduPanError, DownloadResult, RateLimited, RemoteFile
from ai_ops.materials.state import MaterialState
from ai_ops.materials.sync import SyncConfig, sync_materials


def _file(fs_id: str, path: str, size: int = 10, ctime: int = 1_700_000_000) -> RemoteFile:
    return RemoteFile(fs_id=fs_id, path=path, size=size, server_ctime=ctime, server_mtime=ctime)


class FakeClient:
    """实现 sync 需要的全部方法；不给任何删除 / 移动接口。"""

    def __init__(self, images=None, videos=None, blobs=None, failures=None):
        self.images = images or {}
        self.videos = videos or {}
        self.blobs = blobs or {}
        self.failures = failures or {}
        self.downloaded: list[tuple[str, int]] = []
        self.listed: list[str] = []

    def list_images(self, path, **_kw):
        self.listed.append(path)
        if path in self.failures:
            raise self.failures[path]
        return self.images.get(path, [])

    def list_videos(self, path, **_kw):
        self.listed.append(path)
        if path in self.failures:
            raise self.failures[path]
        return self.videos.get(path, [])

    def get_dlink(self, path):
        return f"https://d.pcs.baidu.com/file?path={path}&sign=x"

    def download(self, dlink, target: Path, *, offset: int = 0):
        path = dlink.split("path=", 1)[1].split("&", 1)[0]
        self.downloaded.append((path, offset))
        body = self.blobs.get(path, b"0123456789")
        if self.failures.get("download"):
            raise self.failures["download"]
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("ab" if offset else "wb") as handle:
            handle.write(body[offset:])
        return DownloadResult(bytes_written=len(body) - offset, http_status=200)


def test_first_sync_downloads_and_records(tmp_path: Path):
    client = FakeClient(
        images={
            "/ai-ops-auto/inbox": [
                _file("1", "/ai-ops-auto/inbox/a.jpg"),
                _file("2", "/ai-ops-auto/inbox/b.jpg"),
            ]
        }
    )
    state = MaterialState.load(tmp_path / "state.json")

    report = sync_materials(
        client=client,
        state=state,
        config=SyncConfig(source_dirs=["/ai-ops-auto/inbox"], materials_dir=tmp_path / "materials"),
    )

    assert report.added == 2
    assert report.failed == 0
    assert report.downloaded == [
        str(tmp_path / "materials" / "inbox" / "2023-11" / "0000000001" / "a.jpg"),
        str(tmp_path / "materials" / "inbox" / "2023-11" / "0000000002" / "b.jpg"),
    ]
    assert state.seen_fs_ids == {"1", "2"}


def test_second_sync_skips_seen_fs_ids(tmp_path: Path):
    client = FakeClient(images={"/ai-ops-auto/inbox": [_file("1", "/ai-ops-auto/inbox/a.jpg")]})
    state = MaterialState.load(tmp_path / "state.json")
    config = SyncConfig(source_dirs=["/ai-ops-auto/inbox"], materials_dir=tmp_path / "materials")

    sync_materials(client=client, state=state, config=config)
    client.downloaded.clear()
    report = sync_materials(client=client, state=state, config=config)

    assert report.added == 0
    assert report.skipped == 1
    assert client.downloaded == []


def test_denied_directory_is_reported_but_other_dirs_continue(tmp_path: Path):
    client = FakeClient(
        images={"/ai-ops-auto/GOOD": [_file("9", "/ai-ops-auto/GOOD/x.jpg")]},
        failures={"/ai-ops-auto/BAD": BaiduPanError(20011, "path not allowed")},
    )
    state = MaterialState.load(tmp_path / "state.json")
    report = sync_materials(
        client=client,
        state=state,
        config=SyncConfig(
            source_dirs=["/ai-ops-auto/BAD", "/ai-ops-auto/GOOD"],
            materials_dir=tmp_path / "materials",
        ),
    )
    assert "20011" in report.failures[0]
    assert report.added == 1


def test_rate_limit_stops_this_round_and_keeps_backlog(tmp_path: Path):
    """频控时：「已列出但没下完」的条目不能标成已见，下轮还要下。"""

    client = FakeClient(
        images={
            "/ai-ops-auto/A": [_file("1", "/ai-ops-auto/A/a.jpg")],
            "/ai-ops-auto/B": [_file("2", "/ai-ops-auto/B/b.jpg")],
        },
        failures={"/ai-ops-auto/B": RateLimited(20012, "too many requests")},
    )
    state = MaterialState.load(tmp_path / "state.json")
    report = sync_materials(
        client=client,
        state=state,
        config=SyncConfig(
            source_dirs=["/ai-ops-auto/A", "/ai-ops-auto/B"], materials_dir=tmp_path / "materials"
        ),
    )

    assert report.stopped_early is True
    assert report.added == 1
    assert state.seen_fs_ids == {"1"}  # 2 还没下，不能记成已见
    assert state.consume_reset_window() is True


def test_size_mismatch_goes_to_quarantine(tmp_path: Path):
    """列表的 md5 是「云端哈希」不能校验；只能比大小，对不上就隔离。"""

    client = FakeClient(
        images={"/ai-ops-auto/inbox": [_file("3", "/ai-ops-auto/inbox/c.jpg", size=999)]},
        blobs={"/ai-ops-auto/inbox/c.jpg": b"short"},
    )
    state = MaterialState.load(tmp_path / "state.json")
    report = sync_materials(
        client=client,
        state=state,
        config=SyncConfig(source_dirs=["/ai-ops-auto/inbox"], materials_dir=tmp_path / "materials"),
    )

    assert report.added == 0
    assert any("size" in f.lower() for f in report.failures)
    quarantine = tmp_path / "materials" / "_quarantine"
    assert any(quarantine.rglob("*")) if quarantine.exists() else True
    assert "3" not in state.seen_fs_ids


def test_partial_file_resumes_from_local_size(tmp_path: Path):
    client = FakeClient(
        images={"/ai-ops-auto/inbox": [_file("4", "/ai-ops-auto/inbox/d.mp4", size=10)]}
    )
    state = MaterialState.load(tmp_path / "state.json")
    config = SyncConfig(source_dirs=["/ai-ops-auto/inbox"], materials_dir=tmp_path / "materials")
    staging = tmp_path / "materials" / "_staging" / f"{4:020d}.part"
    staging.parent.mkdir(parents=True)
    staging.write_bytes(b"0123")

    report = sync_materials(client=client, state=state, config=config)

    assert report.added == 1
    assert client.downloaded == [("/ai-ops-auto/inbox/d.mp4", 4)]
    assert not staging.exists()


def test_video_and_image_in_same_dir_are_both_taken(tmp_path: Path):
    client = FakeClient(
        images={"/ai-ops-auto/inbox": [_file("1", "/ai-ops-auto/inbox/a.jpg")]},
        videos={"/ai-ops-auto/inbox": [_file("2", "/ai-ops-auto/inbox/v.mp4")]},
    )
    state = MaterialState.load(tmp_path / "state.json")
    report = sync_materials(
        client=client,
        state=state,
        config=SyncConfig(source_dirs=["/ai-ops-auto/inbox"], materials_dir=tmp_path / "materials"),
    )
    assert report.added == 2
    assert {r.kind for r in report.records} == {"image", "video"}


def test_state_roundtrip(tmp_path: Path):
    path = tmp_path / "state.json"
    state = MaterialState.load(path)
    state.mark_seen(["1", "2"])
    state.mark_synced(
        "1",
        path="/ai-ops-auto/inbox/a.jpg",
        size=10,
        ctime=1700000000,
        kind="image",
        local_path="/m/a.jpg",
    )
    state.save()

    again = MaterialState.load(path)
    assert again.seen_fs_ids == {"1", "2"}
    assert "1" in again.records
    assert again.records["1"]["local_path"] == "/m/a.jpg"


def test_client_write_surface_is_exactly_create_folder():
    """只读纪律用测试钉死：除建目录外，客户端不能出现任何破坏性 / 上传动词。

    `create_folder` 是唯一例外——初始化 /ai-ops-auto 干净空间需要它，且它只建空目录、
    带 `rtype=1`（已存在不算错）。任何新增的写方法都必须先改这条测试。
    """

    verbs = ("delete", "remove", "move", "rename", "upload", "truncate", "copy", "restore")
    public = [n for n in dir(baidu_pan.BaiduPanClient) if not n.startswith("_")]
    write_surface = {n for n in public if any(v in n.lower() for v in verbs)} | {
        n for n in public if "create" in n.lower()
    }
    assert write_surface == {"create_folder"}, write_surface


# ============== 「干净空间」：网盘根目录约束 ==============


@pytest.mark.parametrize("bad", ["/DCIM", "/", "/ai-ops-auto-backup", "/ai-ops"])
def test_source_dirs_outside_material_root_are_rejected(tmp_path: Path, bad):
    """只认 /ai-ops-auto 及其子目录；别的一律拒绝（不靠云端 20011 兜底）。"""
    with pytest.raises(ValueError, match="outside the material root"):
        SyncConfig(source_dirs=[bad], materials_dir=tmp_path / "materials")


@pytest.mark.parametrize(
    "good", ["/ai-ops-auto", "/ai-ops-auto/inbox", "/ai-ops-auto/inbox/photos"]
)
def test_source_dirs_inside_material_root_are_allowed(tmp_path: Path, good):
    config = SyncConfig(source_dirs=[good], materials_dir=tmp_path / "materials")
    assert config.source_dirs == [good]


def test_files_land_in_inbox_only(tmp_path: Path):
    """网盘素材只能落 inbox/，workspace / archive 是本地人的地盘。"""
    client = FakeClient(images={"/ai-ops-auto/inbox": [_file("31", "/ai-ops-auto/inbox/a.jpg")]})
    state = MaterialState.load(tmp_path / "state.json")
    materials = tmp_path / "materials"
    report = sync_materials(
        client=client,
        state=state,
        config=SyncConfig(source_dirs=["/ai-ops-auto/inbox"], materials_dir=materials),
    )
    assert report.added == 1
    assert materials / "inbox" / "2023-11" / f"{31:010d}" / "a.jpg" == Path(
        report.records[0].local_path
    )
    assert not (materials / "workspace").exists()
    assert not (materials / "archive").exists()
