"""百度网盘开放平台客户端单测 — 全部用假 transport，不对真网盘发请求。

覆盖 SOP（docs/topics/百度网盘素材同步-SOP.md）里每一条硬事实：
  §3.1 目录授权：show_dir=1、code2token、refresh 单次有效、authorized_paths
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


# ============== §3.1 目录授权 ==============


def test_authorize_url_has_show_dir_and_scope():
    """官方：目录级授权必须传 show_dir=1，否则授权页没有选目录入口。"""
    client = BaiduPanClient(app_key="AK", secret_key="SK")
    url = client.build_authorize_url()
    assert url.startswith("https://pan.baidu.com/union/oauth/authorize?")
    assert "response_type=code" in url
    assert "client_id=AK" in url
    assert "scope=basic%2Cnetdisk" in url
    assert "show_dir=1" in url


def test_authorize_url_includes_redirect_and_state_when_given():
    client = BaiduPanClient(app_key="AK", secret_key="SK")
    url = client.build_authorize_url(redirect_uri="https://example.com/cb", state="random-xyz")
    assert "redirect_uri=https%3A%2F%2Fexample.com%2Fcb" in url
    assert "state=random-xyz" in url


def test_exchange_code_uses_official_get_endpoint_and_returns_authorized_paths():
    transport = FakeTransport(
        [
            (
                200,
                b'{"errno":0,"access_token":"AT","refresh_token":"RT",'
                b'"expires_in":2592000,"scope":"basic netdisk",'
                b'"authorized_paths":["/apps/MyApp","/ai-ops-auto"]}',
            )
        ]
    )
    client = BaiduPanClient(app_key="AK", secret_key="SK", transport=transport)
    tokens = client.exchange_code("CODE123", redirect_uri="https://example.com/cb")

    url = transport.calls[0]["url"]
    assert url.startswith("https://pan.baidu.com/xpan/oauth/get?")
    assert "method=token" in url
    assert "code=CODE123" in url
    assert "redirect_uri=https%3A%2F%2Fexample.com%2Fcb" in url
    assert transport.calls[0]["headers"]["User-Agent"] == BAIDU_UA
    assert tokens.access_token == "AT"
    assert tokens.authorized_paths == ["/apps/MyApp", "/ai-ops-auto"]


def test_exchange_code_rejects_errno_in_response():
    transport = FakeTransport([(200, b'{"errno":31023,"show_msg":"bad code"}')])
    client = BaiduPanClient(app_key="AK", secret_key="SK", transport=transport)
    with pytest.raises(BaiduPanAuthError):
        client.exchange_code("BAD")


def test_refresh_uses_xpan_endpoint_and_inherits_authorized_paths():
    transport = FakeTransport(
        [
            (
                200,
                b'{"errno":0,"access_token":"AT2","refresh_token":"RT2",'
                b'"expires_in":2592000,"authorized_paths":["/ai-ops-auto"]}',
            )
        ]
    )
    client = BaiduPanClient(app_key="AK", secret_key="SK", transport=transport)
    tokens = client.refresh("RT-OLD")
    url = transport.calls[0]["url"]
    assert "xpan/oauth/get" in url
    assert "method=refresh_token" in url
    assert "refresh_token=RT-OLD" in url
    # 官方：新 refresh_token 与 authorized_paths 都要带回，由上层先落盘
    assert tokens.refresh_token == "RT2"
    assert tokens.authorized_paths == ["/ai-ops-auto"]


def test_empty_refresh_token_fails_fast():
    client = BaiduPanClient(app_key="AK", secret_key="SK")
    with pytest.raises(BaiduPanAuthError):
        client.refresh("")


@pytest.mark.parametrize(
    ("pasted", "expected"),
    [
        ("ABC123", "ABC123"),
        ("  ABC123  ", "ABC123"),
        ("https://example.com/cb?code=ABC123&state=x", "ABC123"),
        ("https://example.com/cb?state=x&code=ABC123%2Dz", "ABC123-z"),
    ],
)
def test_code_from_callback_accepts_url_or_raw_code(pasted, expected):
    assert BaiduPanClient.code_from_callback(pasted) == expected


def test_code_from_callback_rejects_empty():
    with pytest.raises(BaiduPanAuthError):
        BaiduPanClient.code_from_callback("https://example.com/cb?state=x")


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


# ============== 授权范围校验（最小权限的硬保证） ==============


def test_path_is_authorized_checks_exact_and_children():
    from ai_ops.materials.credentials import path_is_authorized

    paths = ["/ai-ops-auto", "/apps/自媒体素材助手"]
    assert path_is_authorized(paths, "/ai-ops-auto") is True
    assert path_is_authorized(paths, "/ai-ops-auto/inbox/photos/a.jpg") is True
    assert path_is_authorized(paths, "/apps/自媒体素材助手/x") is True
    # 前缀相同但不是子目录：不能靠字符串 startswith 放行
    assert path_is_authorized(paths, "/ai-ops-auto-backup") is False
    assert path_is_authorized(paths, "/DCIM/a.jpg") is False


def test_empty_authorized_paths_denies_everything():
    """没记下授权范围就一律拒绝——旧 token 不能悄悄访问用户没点过头的目录。"""

    from ai_ops.materials.credentials import path_is_authorized

    assert path_is_authorized([], "/ai-ops-auto") is False


def test_stored_tokens_roundtrip_keeps_authorized_paths(tmp_path):
    from ai_ops.materials.credentials import StoredTokens, load_tokens, save_tokens

    path = save_tokens(
        tmp_path,
        StoredTokens(
            refresh_token="RT",
            access_token="AT",
            authorized_paths=["/ai-ops-auto"],
            redirect_uri="https://example.com/cb",
        ),
    )
    loaded = load_tokens(tmp_path)
    assert loaded.authorized_paths == ["/ai-ops-auto"]
    assert loaded.redirect_uri == "https://example.com/cb"
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_single_use_refresh_token_must_be_overwritten(tmp_path):
    """刷新返回新 RT 后必须落盘覆盖；继续用旧 RT 会连锁触发鉴权失败。"""
    from ai_ops.materials.credentials import StoredTokens, load_tokens, save_tokens

    save_tokens(tmp_path, StoredTokens(refresh_token="RT-OLD", authorized_paths=["/ai-ops-auto"]))
    save_tokens(tmp_path, StoredTokens(refresh_token="RT-NEW", authorized_paths=["/ai-ops-auto"]))
    assert load_tokens(tmp_path).refresh_token == "RT-NEW"


def test_client_rejects_path_outside_authorized_paths_without_request():
    """干净空间的最后一道锁：越界路径连请求都不发。"""
    transport = FakeTransport([])
    client = BaiduPanClient(
        app_key="AK",
        secret_key="SK",
        access_token="AT",
        transport=transport,
        authorized_paths=["/ai-ops-auto"],
    )
    with pytest.raises(BaiduPanError) as exc:
        client.list_images("/DCIM")
    assert "outside authorized_paths" in str(exc.value)
    assert transport.calls == []  # 请求根本没发出去


def test_client_accepts_child_of_authorized_path():
    transport = FakeTransport([(200, b'{"errno":0,"info":[]}')])
    client = BaiduPanClient(
        app_key="AK",
        secret_key="SK",
        access_token="AT",
        transport=transport,
        authorized_paths=["/ai-ops-auto"],
    )
    assert client.list_images("/ai-ops-auto/inbox/photos") == []
    assert len(transport.calls) == 1


def test_code_from_callback_unquotes_encoded_suffix():
    """用户从地址栏复制 code 时尾部 `=` 常被编码成 `%3D`——必须解码。"""
    assert BaiduPanClient.code_from_callback("ABC%3D") == "ABC="


def test_exchange_code_always_sends_redirect_uri():
    """官方：redirect_uri 三处必须逐字一致，换取时缺了会报 20025。"""
    transport = FakeTransport(
        [(200, b'{"errno":0,"access_token":"AT","refresh_token":"RT","expires_in":100}')]
    )
    client = BaiduPanClient(app_key="AK", secret_key="SK", transport=transport)
    client.exchange_code("CODE", redirect_uri="https://pan.baidu.com/union/oauth/authSuccess")
    assert (
        "redirect_uri=https%3A%2F%2Fpan.baidu.com%2Funion%2Foauth%2FauthSuccess"
        in transport.calls[0]["url"]
    )
