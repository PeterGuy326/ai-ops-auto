"""`ai-ops materials ...` 命令层测试 — 全 mock，不触网、不读真 .env。

重点不是「命令能跑」，而是**出问题时人能不能看懂**：
  - 没凭证 → 明确说去控制台拿 AppKey，不抛栈
  - 没授权 → 明确说先跑 auth
  - 缺 UID → 明确说下载接口必填 user_id
  - 目录越权 → 退出码 2，并把「去控制台做目录授权」打出来
  - 频控 → 退出码 3
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ai_ops import cli
from ai_ops.materials import cli_commands, credentials
from ai_ops.materials.baidu_pan import BaiduPanError, RateLimited, RemoteFile

runner = CliRunner()


def _json_from_output(output: str) -> dict:
    """只取 stdout 里的 JSON 块。

    全量跑时 pytest 的 logging 插件会把别的 handler 的报错打到捕获的 stdout 里，
    直接 json.loads(result.output) 会被这行日志噎住。取最后一个 '{' 开头的整块。
    """

    start = output.find("{")
    assert start >= 0, output
    return json.loads(output[start:])


class _Settings:
    def __init__(self, tmp_path: Path, **kw):
        self.data_dir = tmp_path
        self.baidu_pan_app_key = kw.get("app_key", "")
        self.baidu_pan_secret_key = kw.get("secret_key", "")
        self.baidu_pan_app_id = ""
        self.baidu_pan_uid = kw.get("uid", "")
        self.baidu_pan_source_dirs = kw.get("source_dirs", "")
        self.baidu_pan_app_reviewed = kw.get("reviewed", False)


@pytest.fixture
def patched_settings(monkeypatch, tmp_path):
    def _make(**kw):
        settings = _Settings(tmp_path, **kw)
        monkeypatch.setattr(cli_commands, "_settings", lambda: settings)
        return settings

    return _make


def test_sync_without_credentials_fails_with_actionable_message(patched_settings):
    patched_settings(source_dirs="/DCIM")
    result = runner.invoke(cli.app, ["materials", "sync"])
    assert result.exit_code != 0
    assert "BAIDU_PAN_APP_KEY" in result.output


def test_sync_without_authorization_says_run_auth(patched_settings):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    result = runner.invoke(cli.app, ["materials", "sync"])
    assert result.exit_code != 0
    assert "materials auth" in result.output


def test_sync_without_uid_explains_user_id_requirement(patched_settings, monkeypatch, tmp_path):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )

    class FakeClient:
        def __init__(self, **kw):
            self.user_id = ""

        def refresh(self, token):
            from ai_ops.materials.baidu_pan import Tokens

            return Tokens(access_token="AT", refresh_token="RT", expires_in=100)

    monkeypatch.setattr(cli_commands, "BaiduPanClient", FakeClient)
    result = runner.invoke(cli.app, ["materials", "sync"])
    assert result.exit_code != 0
    assert "BAIDU_PAN_UID" in result.output


def test_status_reports_quota_tier_and_auth(patched_settings, tmp_path):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM,/Pictures")
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )
    result = runner.invoke(cli.app, ["materials", "status", "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["authorized"] is True
    assert payload["quota"]["requests_per_hour"] == 10
    assert payload["source_dirs"] == ["/DCIM", "/Pictures"]


def _fake_client_factory(behaviour):
    class FakeClient:
        def __init__(self, **kw):
            self.user_id = "42"
            self.app_id = "APPID"

        def refresh(self, token):
            from ai_ops.materials.baidu_pan import Tokens

            return Tokens(access_token="AT", refresh_token=token, expires_in=100)

        def list_images(self, path, **_kw):
            return behaviour(path, "images")

        def list_videos(self, path, **_kw):
            return behaviour(path, "videos")

    return FakeClient


def test_list_exits_2_and_hints_directory_authorization_on_20011(
    patched_settings, monkeypatch, tmp_path
):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )

    def behaviour(path, kind):
        raise BaiduPanError(20011, "path not allowed")

    monkeypatch.setattr(cli_commands, "BaiduPanClient", _fake_client_factory(behaviour))
    result = runner.invoke(cli.app, ["materials", "list"])
    assert result.exit_code == 2
    assert "20011" in result.output
    assert "目录授权" in result.output


def test_list_exits_3_on_rate_limit(patched_settings, monkeypatch, tmp_path):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )

    def behaviour(path, kind):
        raise RateLimited(20012, "too many")

    monkeypatch.setattr(cli_commands, "BaiduPanClient", _fake_client_factory(behaviour))
    result = runner.invoke(cli.app, ["materials", "list"])
    assert result.exit_code == 3


def test_list_ok_prints_totals(patched_settings, monkeypatch, tmp_path):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )

    def behaviour(path, kind):
        if kind == "videos":
            return []
        return [RemoteFile(fs_id="1", path="/DCIM/a.jpg", size=10, server_ctime=1, server_mtime=1)]

    monkeypatch.setattr(cli_commands, "BaiduPanClient", _fake_client_factory(behaviour))
    result = runner.invoke(cli.app, ["materials", "list", "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["/DCIM"]["images_total"] == 1


def test_sync_dry_run_does_not_download(patched_settings, monkeypatch, tmp_path):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/ai-ops-auto/inbox/photos")
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )
    calls: list[str] = []

    def behaviour(path, kind):
        calls.append(kind)
        if kind == "images":
            return [
                RemoteFile(fs_id="7", path="/DCIM/x.jpg", size=5, server_ctime=1, server_mtime=1)
            ]
        return []

    monkeypatch.setattr(cli_commands, "BaiduPanClient", _fake_client_factory(behaviour))
    result = runner.invoke(cli.app, ["materials", "sync", "--dry-run", "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["dry_run"] is True
    assert payload["pending"][0]["fs_id"] == "7"
    assert not (tmp_path / "materials" / "_staging").exists()


def test_sync_without_explicit_source_dirs_uses_layout_default(
    patched_settings, monkeypatch, tmp_path
):
    """没配 BAIDU_PAN_SOURCE_DIRS 时用布局默认的 inbox 子目录，而不是「不跑」。"""

    patched_settings(app_key="AK", secret_key="SK", source_dirs="")
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )
    seen: list[str] = []

    def behaviour(path, kind):
        seen.append(path)
        return []

    monkeypatch.setattr(cli_commands, "BaiduPanClient", _fake_client_factory(behaviour))
    result = runner.invoke(cli.app, ["materials", "sync"])
    assert result.exit_code == 0, result.output
    assert set(seen) == {"/ai-ops-auto/inbox/photos", "/ai-ops-auto/inbox/videos"}


def test_config_errors_are_one_line_without_usage_noise(patched_settings, tmp_path):
    """配置类错误只该给一行结论 + 去哪解决；带一页 Usage 会把人推回「看不懂」。"""

    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    result = runner.invoke(cli.app, ["materials", "sync"])
    assert result.exit_code == 2
    assert "还没有授权" in result.output
    assert "Usage:" not in result.output
    assert "Invalid value" not in result.output


def test_init_dirs_local_only_builds_three_layers(patched_settings, tmp_path):
    patched_settings()
    result = runner.invoke(cli.app, ["materials", "init-dirs", "--local-only", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["pan_root"] == "/ai-ops-auto"
    for name in ("inbox", "workspace", "archive"):
        assert (tmp_path / "materials" / name).is_dir()
    assert payload["local_created"], "首次应该报告新建了哪些目录"


def test_init_dirs_creates_pan_tree_top_down(patched_settings, monkeypatch, tmp_path):
    """create 要求父目录已存在，所以必须自顶向下、且重复执行不报错。"""

    patched_settings(app_key="AK", secret_key="SK")
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )
    order: list[str] = []
    existing = {"/ai-ops-auto/inbox/photos"}  # 模拟上次已经建过的

    class FakeClient:
        def __init__(self, **kw):
            self.user_id = "42"

        def refresh(self, token):
            from ai_ops.materials.baidu_pan import Tokens

            return Tokens(access_token="AT", refresh_token=token, expires_in=100)

        def create_folder(self, path):
            order.append(path)
            if path in existing:
                return False
            existing.add(path)
            return True

    monkeypatch.setattr(cli_commands, "BaiduPanClient", FakeClient)
    result = runner.invoke(cli.app, ["materials", "init-dirs", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)

    assert order[0] == "/ai-ops-auto"  # 父目录先建
    assert payload["pan_created"] == [
        "/ai-ops-auto",
        "/ai-ops-auto/inbox",
        "/ai-ops-auto/inbox/videos",
        "/ai-ops-auto/workspace",
        "/ai-ops-auto/archive",
    ]
    assert payload["pan_existing"] == ["/ai-ops-auto/inbox/photos"]
    assert payload["pan_sync_dirs"] == [
        "/ai-ops-auto/inbox/photos",
        "/ai-ops-auto/inbox/videos",
    ]


# ============== volumes / vlog ==============


def _have_ffmpeg() -> bool:
    return __import__("shutil").which("ffmpeg") is not None


def _seed_state(tmp_path: Path, *, with_probe: bool = True) -> dict:
    """造一个「同步过、探测过」的素材库。

    CI 上**没有 ffmpeg**，所以素材用占位字节；volumes / 报错路径不需要真解码。
    要真出片的那条测试用 `_require_ffmpeg` 跳过。
    """

    from datetime import datetime, timezone

    from ai_ops.materials.state import MaterialState

    state = MaterialState.load(tmp_path / "materials" / ".state" / "state.json")
    inbox = tmp_path / "materials" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    import subprocess

    import shutil as _sh

    ffmpeg = _sh.which("ffmpeg")

    if ffmpeg is None:
        # 无 ffmpeg 环境：只造路径和记录，够 volumes / 参数校验用
        records = {}
        for index, (hour, kind) in enumerate([(9, "image"), (18, "image"), (10, "video")], start=1):
            suffix = ".jpg" if kind == "image" else ".mp4"
            path = inbox / f"{index}{suffix}"
            path.write_bytes(b"placeholder")
            records[str(index)] = (path, hour, kind)
        for fs_id, (path, hour, kind) in records.items():
            state.records[fs_id] = {
                "local_path": str(path),
                "kind": kind,
                "path": f"/ai-ops-auto/inbox/photos/{fs_id}",
                "taken_at": int(datetime(2024, 5, 1, hour, tzinfo=timezone.utc).timestamp())
                if with_probe
                else None,
                "taken_at_source": "exif" if with_probe else "none",
                "uploaded_at": int(datetime(2024, 5, 2, 22, tzinfo=timezone.utc).timestamp()),
            }
        state.save()
        return state.records

    for index, (hour, kind) in enumerate([(9, "image"), (18, "image"), (10, "video")], start=1):
        if kind == "image":
            path = inbox / f"{index}.jpg"
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=size=200x300:duration=1",
                    "-frames:v",
                    "1",
                    str(path),
                ],
                check=True,
                capture_output=True,
            )
        else:
            path = inbox / f"{index}.mp4"
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=size=200x300:rate=10:duration=1",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(path),
                ],
                check=True,
                capture_output=True,
            )
        state.records[str(index)] = {
            "local_path": str(path),
            "kind": kind,
            "path": f"/ai-ops-auto/inbox/photos/{index}",
            "taken_at": int(datetime(2024, 5, 1, hour, tzinfo=timezone.utc).timestamp())
            if with_probe
            else None,
            "taken_at_source": "exif" if with_probe else "none",
            "uploaded_at": int(datetime(2024, 5, 2, 22, tzinfo=timezone.utc).timestamp()),
        }
    state.save()
    return state.records


def test_volumes_reads_the_same_state_as_sync(patched_settings, tmp_path, monkeypatch):
    """sync / status / vlog 必须读同一个状态文件（曾出现 state.json vs records.json）。"""

    patched_settings()
    _seed_state(tmp_path)
    result = runner.invoke(cli.app, ["materials", "volumes", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["volumes"][0]["day"] == "2024-05-01"
    assert payload["volumes"][0]["count"] == 3


@pytest.mark.skipif(not _have_ffmpeg(), reason="需要 ffmpeg")
def test_vlog_command_produces_mp4_in_workspace(patched_settings, tmp_path):
    patched_settings()
    _seed_state(tmp_path)
    result = runner.invoke(cli.app, ["materials", "vlog", "--day", "2024-05-01", "--json"])
    assert result.exit_code == 0, result.output
    payload = _json_from_output(result.output)
    out = Path(payload["vlogs"][0]["output_path"])
    assert out.exists() and out.suffix == ".mp4"
    assert out.parent.name == "workspace", "成片只能落 workspace/"
    assert payload["vlogs"][0]["segments"] == 3


def test_vlog_without_that_day_fails_with_clear_message(patched_settings, tmp_path):
    patched_settings()
    _seed_state(tmp_path)
    result = runner.invoke(cli.app, ["materials", "vlog", "--day", "2020-01-01"])
    assert result.exit_code == 2
    assert "没有素材" in result.output
    assert "Usage:" not in result.output


def test_vlog_rejects_bad_date(patched_settings, tmp_path):
    patched_settings()
    _seed_state(tmp_path)
    result = runner.invoke(cli.app, ["materials", "vlog", "--day", "5/1"])
    assert result.exit_code == 2
    assert "YYYY-MM-DD" in result.output


def test_old_device_code_token_is_rejected(patched_settings, tmp_path):
    """没有 authorized_paths 的旧 token 读不到 /ai-ops-auto，必须明确拒绝。"""

    patched_settings(app_key="AK", secret_key="SK", source_dirs="/ai-ops-auto/inbox/photos")
    credentials.save_refresh_token(tmp_path / "materials" / ".state", "RT")
    result = runner.invoke(cli.app, ["materials", "list"])
    assert result.exit_code == 2
    assert "authorized_paths" in result.output
    assert "ai-ops materials auth" in result.output


def test_auth_prints_authorize_url_with_show_dir(patched_settings):
    patched_settings(app_key="AK", secret_key="SK")
    result = runner.invoke(cli.app, ["materials", "auth", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert "show_dir=1" in payload["authorize_url"]
    assert payload["show_dir"] is True


def test_auth_with_code_saves_authorized_paths(patched_settings, monkeypatch, tmp_path):
    patched_settings(app_key="AK", secret_key="SK")

    class FakeClient:
        def __init__(self, **kw):
            pass

        @staticmethod
        def code_from_callback(text):
            return text

        def exchange_code(self, code, *, redirect_uri=""):
            from ai_ops.materials.baidu_pan import Tokens

            return Tokens(
                access_token="AT",
                refresh_token="RT-NEW",
                expires_in=100,
                authorized_paths=["/apps/自媒体素材助手", "/ai-ops-auto"],
            )

    monkeypatch.setattr(cli_commands, "BaiduPanClient", FakeClient)
    result = runner.invoke(cli.app, ["materials", "auth", "--code", "CODE", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert "/ai-ops-auto" in payload["authorized_paths"]
    stored = credentials.load_tokens(tmp_path / "materials" / ".state")
    assert stored.refresh_token == "RT-NEW"
    assert stored.authorized_paths == ["/apps/自媒体素材助手", "/ai-ops-auto"]
