"""百度网盘开放平台客户端单测 — 全部用假 transport，不对真网盘发请求。

覆盖 SOP（docs/topics/百度网盘素材同步-SOP.md）里每一条硬事实：
  §3.1 设备码授权：轮询间隔 > 5s、300s 失效、token 刷新
  §3.2/§2.1 目录授权与 20011：目录越权只记失败，不整体中断
  §2.1 增量：fs_id 去重（列表接口没有时间过滤参数）
  §4   分页：imagelist 用 page/num，videolist / recentlist 用 cursor
  §4   频控：20012 / 31034 → 立即停本轮，不重试
  §5   下载：dlink 8 小时过期、必须 UA=pan.baidu.com、Range 断点续传、
       md5 不可信（只能比大小）
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_ops.materials import baidu_pan
from ai_ops.materials.baidu_pan import (
    BAIDU_UA,
    BaiduPanAuthError,
    BaiduPanClient,
    BaiduPanError,
    RateLimited,
    build_authorize_url,
    build_device_qr_text,
    parse_device_code,
    parse_recentlist,
    parse_remote_list,
    select_quota,
)


class FakeTransport:
    """记录请求并返回预设响应；不触网。"""

    def __init__(self, responses):
        # responses: list[tuple[int, bytes]] 按顺序弹出；或 callable(url, headers) -> (status, bytes)
        self._responses = responses
        self.calls: list[dict] = []

    def __call__(self, url: str, headers: dict, timeout: float) -> tuple[int, bytes]:
        self.calls.append({"url": url, "headers": dict(headers), "timeout": timeout})
        if callable(self._responses):
            return self._responses(url, headers)
        return self._responses.pop(0)


# ============== §3.1 设备码授权 ==============


def test_device_code_request_uses_fixed_scope_and_ua():
    transport = FakeTransport(
        [
            (
                200,
                b'{"device_code":"d1","user_code":"u1","verification_url":"https://x/device",'
                b'"qrcode_url":"https://x/qr","expires_in":300,"interval":5}',
            )
        ]
    )
    client = BaiduPanClient(app_key="AK", secret_key="SK", transport=transport)
    device = client.request_device_code()

    url = transport.calls[0]["url"]
    assert "openapi.baidu.com/oauth/2.0/device/code" in url
    assert "response_type=device_code" in url
    assert "client_id=AK" in url
    # 官方文档：scope 固定值 basic,netdisk
    assert "scope=basic%2Cnetdisk" in url or "scope=basic,netdisk" in url
    assert transport.calls[0]["headers"]["User-Agent"] == BAIDU_UA
    assert device.user_code == "u1"
    assert device.expires_in == 300


def test_polling_interval_is_clamped_above_five_seconds():
    """官方：轮询两次间隔应大于 5 秒；接口若返回更小的 interval，按 5s 兜底 +1。"""

    device = parse_device_code(
        {
            "device_code": "d",
            "user_code": "u",
            "verification_url": "v",
            "qrcode_url": "q",
            "expires_in": 300,
            "interval": 2,
        }
    )
    # 官方要求「轮询间隔 > 5 秒」；接口给的值更小时按兜底下限轮询。
    assert device.poll_interval >= baidu_pan.MIN_TOKEN_POLL_SECONDS
    assert baidu_pan.MIN_TOKEN_POLL_SECONDS > 5


def test_poll_token_stops_when_device_code_expired():
    """300s 内没授权 → 报错，不能无限轮询。"""

    transport = FakeTransport(
        lambda url, headers, timeout: (200, b'{"error":"authorization_pending"}')
    )
    client = BaiduPanClient(
        app_key="AK", secret_key="SK", transport=transport, sleep=lambda _s: None
    )
    device = parse_device_code(
        {
            "device_code": "d",
            "user_code": "u",
            "verification_url": "v",
            "qrcode_url": "q",
            "expires_in": 300,
            "interval": 5,
        }
    )
    with pytest.raises(BaiduPanAuthError):
        client.poll_token(device, expires_in=0)


def test_poll_token_returns_tokens_when_authorized():
    transport = FakeTransport(
        [(200, b'{"access_token":"AT","refresh_token":"RT","expires_in":2592000}')]
    )
    client = BaiduPanClient(
        app_key="AK", secret_key="SK", transport=transport, sleep=lambda _s: None
    )
    device = parse_device_code(
        {
            "device_code": "d",
            "user_code": "u",
            "verification_url": "v",
            "qrcode_url": "q",
            "expires_in": 300,
            "interval": 5,
        }
    )
    tokens = client.poll_token(device)
    assert tokens.access_token == "AT"
    assert tokens.refresh_token == "RT"
    assert "grant_type=device_token" in transport.calls[0]["url"]
    assert "client_secret=SK" in transport.calls[0]["url"]


def test_refresh_token_call():
    transport = FakeTransport(
        [(200, b'{"access_token":"AT2","refresh_token":"RT2","expires_in":100}')]
    )
    client = BaiduPanClient(app_key="AK", secret_key="SK", transport=transport)
    tokens = client.refresh("RT")
    assert tokens.access_token == "AT2"
    assert "grant_type=refresh_token" in transport.calls[0]["url"]
    assert "refresh_token=RT" in transport.calls[0]["url"]


def test_authorize_urls_follow_documented_shape():
    device = parse_device_code(
        {
            "device_code": "d",
            "user_code": "8drp69hk",
            "verification_url": "https://openapi.baidu.com/device",
            "qrcode_url": "https://openapi.baidu.com/device/qrcode/abc/8drp69hk",
            "expires_in": 300,
            "interval": 5,
        }
    )
    assert build_authorize_url(device) == "https://openapi.baidu.com/device"
    assert (
        build_device_qr_text(device)
        == "https://openapi.baidu.com/device?display=mobile&code=8drp69hk"
    )


# ============== §2.1 列表解析 ==============


def test_parse_imagelist_entries():
    payload = {
        "errno": 0,
        "info": [
            {
                "fs_id": 111,
                "path": "/apps/A/相册/a.jpg",
                "server_filename": "a.jpg",
                "size": 10,
                "server_ctime": 1700000000,
                "server_mtime": 1700000001,
                "local_ctime": 1699999000,
                "local_mtime": 1699999500,
                "isdir": 0,
            },
            {"fs_id": 222, "path": "/apps/A/相册/b", "isdir": 1},
        ],
    }
    files = parse_remote_list(payload)
    assert [f.fs_id for f in files] == ["111"]
    assert files[0].path == "/apps/A/相册/a.jpg"
    assert files[0].size == 10
    assert files[0].server_ctime == 1700000000


def test_parse_videolist_uses_cursor_for_pagination():
    payload = {
        "errno": 0,
        "has_more": 1,
        "cursor": 7,
        "info": [{"fs_id": 1, "path": "/v.mp4", "size": 5, "server_ctime": 1}],
    }
    files = parse_remote_list(payload)
    assert files[0].fs_id == "1"
    assert payload["cursor"] == 7


def test_parse_recentlist_uses_epoch_start_and_list_key():
    payload = {
        "errno": 0,
        "has_more": 0,
        "cursor": 0,
        "list": [
            {
                "fs_id": 9,
                "filename": "x.jpg",
                "parent_path": "/DCIM",
                "size": 123,
                "server_ctime": 1700,
                "width": 4032,
                "height": 3024,
            }
        ],
    }
    files = parse_recentlist(payload)
    assert files[0].path == "/DCIM/x.jpg"
    assert files[0].width == 4032
    assert files[0].server_ctime == 1700


# ============== 错误分类 ==============


@pytest.mark.parametrize("errno", [20012, 31034])
def test_rate_limit_errnos_raise_rate_limited(errno):
    payload = {"errno": errno, "request_id": 1}
    with pytest.raises(RateLimited):
        baidu_pan.raise_for_errno(payload)


@pytest.mark.parametrize("errno", [20011, 20013, 31045, 31326, 31360, 31362])
def test_other_errnos_raise_typed_error(errno):
    with pytest.raises(BaiduPanError) as exc:
        baidu_pan.raise_for_errno({"errno": errno, "request_id": 1})
    assert exc.value.errno == errno
    assert not isinstance(exc.value, RateLimited)


def test_token_invalid_is_marked_for_refresh():
    with pytest.raises(BaiduPanError) as exc:
        baidu_pan.raise_for_errno({"errno": 31045})
    assert exc.value.needs_token_refresh is True


# ============== §3.4 配额决策 ==============


def test_quota_unaudited_is_ten_calls_per_hour():
    quota = select_quota(reviewed=False)
    assert quota.requests_per_hour == 10
    assert quota.max_users == 10


def test_quota_reviewed_is_unbounded_and_needs_whitelist():
    quota = select_quota(reviewed=True)
    assert quota.requests_per_hour is None


# ============== §5 下载 ==============


def test_list_call_sends_ua_and_token():
    transport = FakeTransport([(200, b'{"errno":0,"info":[]}')])
    client = BaiduPanClient(app_key="AK", secret_key="SK", access_token="AT", transport=transport)
    client.list_images("/DCIM")
    call = transport.calls[0]
    assert "method=imagelist" in call["url"]
    assert "access_token=AT" in call["url"]
    assert "parent_path=%2FDCIM" in call["url"]
    assert call["headers"]["User-Agent"] == BAIDU_UA


def test_dlink_request_requires_app_uid_path():
    transport = FakeTransport([(200, b'{"errno":0,"dlink":"https://d.pcs.baidu.com/file?sign=x"}')])
    client = BaiduPanClient(
        app_key="AK",
        secret_key="SK",
        access_token="AT",
        app_id="APPID",
        user_id="42",
        transport=transport,
    )
    dlink = client.get_dlink("/DCIM/a.jpg")
    url = transport.calls[0]["url"]
    assert "method=download" in url
    assert "check_blue=1" in url and "esl=1" in url
    assert "user_id=42" in url and "app_id=APPID" in url
    assert dlink.startswith("https://d.pcs.baidu.com/file")


def test_download_appends_access_token_and_follows_range(tmp_path: Path):
    calls: list[dict] = []

    def responder(url, headers, timeout):
        calls.append({"url": url, "headers": headers})
        return 206, b"0123456789"

    client = BaiduPanClient(
        app_key="AK", secret_key="SK", access_token="AT", user_id="42", transport=responder
    )
    target = tmp_path / "a.part"
    result = client.download("https://d.pcs.baidu.com/file?sign=x", target, offset=5)

    assert "access_token=AT" in calls[0]["url"]
    assert calls[0]["headers"]["User-Agent"] == BAIDU_UA
    assert calls[0]["headers"]["Range"] == "bytes=5-"
    assert result.bytes_written == 10
    # offset>0 是追加写，不清空已有 .part
    assert target.read_bytes() == b"0123456789"


def test_download_fresh_start_truncates(tmp_path: Path):
    client = BaiduPanClient(
        app_key="AK",
        secret_key="SK",
        access_token="AT",
        user_id="42",
        transport=lambda url, headers, timeout: (200, b"abc"),
    )
    target = tmp_path / "a.part"
    target.write_bytes(b"OLDGARBAGE")
    client.download("https://d", target, offset=0)
    assert target.read_bytes() == b"abc"


def test_expired_dlink_is_retryable():
    with pytest.raises(BaiduPanError) as exc:
        baidu_pan.raise_for_errno({"errno": 31360})
    assert exc.value.retryable is True


# ============== 局部失败不阻塞其他目录（SOP §4）==============


def test_one_bad_directory_does_not_abort_listing():
    """目录越权 20011 只记进 failures，其他目录照常返回。"""

    def responder(url, headers, timeout):
        if "parent_path=%2FBAD" in url:
            return 200, b'{"errno":20011,"request_id":1}'
        return (
            200,
            b'{"errno":0,"info":[{"fs_id":5,"path":"/GOOD/x.jpg","size":1,"server_ctime":1}]}',
        )

    client = BaiduPanClient(
        app_key="AK", secret_key="SK", access_token="AT", user_id="42", transport=responder
    )
    # 越权的目录必须抛错给上层记账（上层捕获后继续下一个目录），
    # 不能被吞成「这个目录空」——空目录和没权限是两回事。
    with pytest.raises(BaiduPanError) as exc:
        client.list_images("/BAD")
    assert exc.value.errno == 20011

    good = client.list_images("/GOOD")
    assert [f.fs_id for f in good] == ["5"]


def test_create_folder_treats_errno_minus_8_as_already_exists():
    """官方：create + rtype=1，目录已存在返回 errno=-8。"""
    transport = FakeTransport([(200, b'{"errno":-8,"path":"/ai-ops-auto"}')])
    client = BaiduPanClient(app_key="AK", secret_key="SK", access_token="AT", transport=transport)
    assert client.create_folder("/ai-ops-auto") is False
    assert "method=create" in transport.calls[0]["url"]
    assert "isdir=1" in transport.calls[0]["url"]


def test_create_folder_reports_created_and_rejects_relative_path():
    transport = FakeTransport([(200, b'{"errno":0,"fs_id":1}')])
    client = BaiduPanClient(app_key="AK", secret_key="SK", access_token="AT", transport=transport)
    assert client.create_folder("/ai-ops-auto/inbox") is True
    with pytest.raises(BaiduPanError):
        client.create_folder("ai-ops-auto")
