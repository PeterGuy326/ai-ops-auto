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
    credentials.save_refresh_token(tmp_path / "materials" / ".state", "RT")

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
    credentials.save_refresh_token(tmp_path / "materials" / ".state", "RT")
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
    credentials.save_refresh_token(tmp_path / "materials" / ".state", "RT")

    def behaviour(path, kind):
        raise BaiduPanError(20011, "path not allowed")

    monkeypatch.setattr(cli_commands, "BaiduPanClient", _fake_client_factory(behaviour))
    result = runner.invoke(cli.app, ["materials", "list"])
    assert result.exit_code == 2
    assert "20011" in result.output
    assert "目录授权" in result.output


def test_list_exits_3_on_rate_limit(patched_settings, monkeypatch, tmp_path):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    credentials.save_refresh_token(tmp_path / "materials" / ".state", "RT")

    def behaviour(path, kind):
        raise RateLimited(20012, "too many")

    monkeypatch.setattr(cli_commands, "BaiduPanClient", _fake_client_factory(behaviour))
    result = runner.invoke(cli.app, ["materials", "list"])
    assert result.exit_code == 3


def test_list_ok_prints_totals(patched_settings, monkeypatch, tmp_path):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    credentials.save_refresh_token(tmp_path / "materials" / ".state", "RT")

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
    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    credentials.save_refresh_token(tmp_path / "materials" / ".state", "RT")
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


def test_sync_without_source_dirs_refuses(patched_settings, tmp_path):
    patched_settings(app_key="AK", secret_key="SK", source_dirs="")
    credentials.save_refresh_token(tmp_path / "materials" / ".state", "RT")
    result = runner.invoke(cli.app, ["materials", "sync"])
    assert result.exit_code == 2
    assert "BAIDU_PAN_SOURCE_DIRS" in result.output


def test_config_errors_are_one_line_without_usage_noise(patched_settings, tmp_path):
    """配置类错误只该给一行结论 + 去哪解决；带一页 Usage 会把人推回「看不懂」。"""

    patched_settings(app_key="AK", secret_key="SK", source_dirs="/DCIM")
    result = runner.invoke(cli.app, ["materials", "sync"])
    assert result.exit_code == 2
    assert "还没有授权" in result.output
    assert "Usage:" not in result.output
    assert "Invalid value" not in result.output
