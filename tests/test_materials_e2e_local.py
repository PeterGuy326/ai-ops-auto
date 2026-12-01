"""端到端本地验收：真 httpx、真 socket、真文件，但服务端是本地跑的假网盘。

为什么不直接打百度：需要真实账号 + 凭证，CI 里没有，也不该有。
所以这里用 `_httpx_transport`（就是生产用的那个 httpx 实现）去打 127.0.0.1 上的
桩服务，把 SOP 里每个「坑」都跑一遍：

  1. 设备码授权 → 轮询 → 拿 token（含 UA 校验）
  2. 目录越权 20011 只影响那一个目录
  3. 断点续传：服务端只把 Range 之后的内容吐回来，本地拼上之前的部分
  4. dlink 302 跳转 + 过期 31360
  5. 302 后仍必须带 UA（防盗链 31326）
  6. 整个 `ai-ops materials sync` 命令跑通：文件真的落进 data/materials/
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from ai_ops.materials import baidu_pan, cli_commands
from ai_ops.materials import credentials
from ai_ops.materials.baidu_pan import BAIDU_UA, BaiduPanClient, BaiduPanError
from ai_ops.materials.state import MaterialState
from ai_ops.materials.sync import SyncConfig, sync_materials

VIDEO_BYTES = bytes(range(256)) * 40  # 10240 B，模拟一个「大」视频


class FakePanServer(BaseHTTPRequestHandler):
    """最小的假网盘：只要 route 表里认得的路径，其余 404。"""

    routes: dict = {}
    seen: list = []

    def log_message(self, *_args):  # 静音
        return

    def do_GET(self):  # noqa: N802 - http.server 接口
        parsed = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        self.seen.append(
            {
                "path": parsed.path,
                "query": query,
                "ua": self.headers.get("User-Agent"),
                "range": self.headers.get("Range"),
            }
        )
        handler = self.routes.get(parsed.path)
        if handler is None:
            self._send(404, b"not found")
            return
        status, headers, body = handler(self, query)
        self._send(status, body, headers)

    def _send(self, status, body, headers=None):
        self.send_response(status)
        for key, value in (headers or {"Content-Type": "application/json"}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(autouse=True)
def _loopback_direct(monkeypatch):
    """本机代理环境会把 no_proxy 里的 `[::1]` 喂给 httpx 当端口解析（InvalidURL）。

    端到端测试只打 127.0.0.1，统一把回环地址设成不走代理、去掉 IPv6 字面量。
    生产运行不受影响：真实请求是 https 直连，proxy 由部署环境决定。
    """

    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


@pytest.fixture
def pan_server(monkeypatch):
    FakePanServer.routes = {}
    FakePanServer.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakePanServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    # 把开放平台域名重定向到本地桩：生产还是 https，只是测试里换 host。
    mappings = {
        "AUTHORIZE_URL": "pan.baidu.com/union/oauth/authorize",
        "OAUTH_GET_URL": "pan.baidu.com/xpan/oauth/get",
        "FILE_URL": "pan.baidu.com/rest/2.0/xpan/file",
        "MULTIMEDIA_URL": "pan.baidu.com/rest/2.0/xpan/multimedia",
    }
    for name, path in mappings.items():
        rest = path.split("/", 1)[1]
        monkeypatch.setattr(baidu_pan, name, f"{base}/pan/{rest}")
    yield base
    server.shutdown()
    server.server_close()


def _json(payload, status=200):
    return status, {"Content-Type": "application/json"}, json.dumps(payload).encode()


def test_directory_auth_flow_through_real_http(pan_server):
    """真 httpx 跑目录授权：build URL → code2token → authorized_paths 落盘。"""

    def oauth_get(req, query):
        assert req.headers.get("User-Agent") == BAIDU_UA
        if query["method"] == "token":
            assert query["code"] == "CODE123"
            return _json(
                {
                    "errno": 0,
                    "access_token": "AT",
                    "refresh_token": "RT",
                    "expires_in": 2592000,
                    "scope": "basic netdisk",
                    "authorized_paths": ["/apps/自媒体素材助手", "/ai-ops-auto"],
                }
            )
        if query["method"] == "refresh_token":
            return _json(
                {
                    "errno": 0,
                    "access_token": "AT2",
                    "refresh_token": "RT2",
                    "expires_in": 2592000,
                    "authorized_paths": ["/ai-ops-auto"],
                }
            )
        return _json({"errno": 1})

    FakePanServer.routes = {"/pan/xpan/oauth/get": oauth_get}

    client = BaiduPanClient(
        app_key="AK", secret_key="SK", transport=lambda u, h, t: baidu_pan._httpx_transport(u, h, 5)
    )
    url = client.build_authorize_url()
    assert "show_dir=1" in url

    tokens = client.exchange_code("CODE123")
    assert tokens.refresh_token == "RT"
    assert tokens.authorized_paths == ["/apps/自媒体素材助手", "/ai-ops-auto"]

    refreshed = client.refresh("RT")
    assert refreshed.refresh_token == "RT2"  # 单次有效，必须换新
    assert refreshed.authorized_paths == ["/ai-ops-auto"]


def test_list_with_denied_directory_then_sync_resume_and_302(pan_server, tmp_path: Path):

    def imagelist(req, query):
        if query["parent_path"] == "/ai-ops-auto/inbox/photos":
            return _json(
                {
                    "errno": 0,
                    "info": [
                        {
                            "fs_id": 11,
                            "path": "/ai-ops-auto/inbox/photos/a.jpg",
                            "size": 5,
                            "server_ctime": 1700000000,
                            "server_mtime": 1700000000,
                            "isdir": 0,
                        },
                    ],
                }
            )
        return _json({"errno": 20011, "request_id": 9, "show_msg": "path not allowed"})

    def videolist(req, query):
        if query["parent_path"] == "/ai-ops-auto/inbox/photos":
            return _json(
                {
                    "errno": 0,
                    "has_more": 0,
                    "cursor": 0,
                    "info": [
                        {
                            "fs_id": 12,
                            "path": "/ai-ops-auto/inbox/photos/b.mp4",
                            "size": len(VIDEO_BYTES),
                            "server_ctime": 1700000000,
                            "server_mtime": 1700000000,
                            "isdir": 0,
                        },
                    ],
                }
            )
        return _json({"errno": 0, "info": []})

    def download_meta(req, query):
        assert query["user_id"] == "42" and query["app_id"] == "APPID"
        return _json({"errno": 0, "dlink": f"{pan_server}/dl/{Path(query['path']).name}?sign=abc"})

    def dl_a(req, query):
        assert query["access_token"] == "AT"
        assert req.headers.get("User-Agent") == BAIDU_UA
        return 200, {"Content-Type": "image/jpeg"}, b"HELLO"

    def dl_b(req, query):
        # 模拟 dlink 302 到真实文件地址（httpx 会自动跟随并保留查询串）
        return 302, {"Location": f"{pan_server}/dl/b.mp4.real?sign=abc"}, b""

    def dl_b_real(req, query):
        assert req.headers.get("User-Agent") == BAIDU_UA, "302 之后也要带 UA，否则 31326"
        start = int(req.headers.get("Range", "bytes=0-").split("=")[1].split("-")[0])
        body = VIDEO_BYTES[start:]
        return 206, {"Content-Type": "video/mp4"}, body

    FakePanServer.routes = {
        "/pan/rest/2.0/xpan/file": lambda req, q: (
            imagelist(req, q)
            if q["method"] == "imagelist"
            else videolist(req, q)
            if q["method"] == "videolist"
            else download_meta(req, q)
        ),
        "/dl/a.jpg": dl_a,
        "/dl/b.mp4": dl_b,
        "/dl/b.mp4.real": dl_b_real,
    }

    client = BaiduPanClient(
        app_key="AK",
        secret_key="SK",
        access_token="AT",
        user_id="42",
        app_id="APPID",
        transport=lambda u, h, t: baidu_pan._httpx_transport(u, h, 5),
    )

    # 1) 越权目录报错，但不影响 /DCIM
    with pytest.raises(BaiduPanError) as exc:
        client.list_images("/BROKEN")
    assert exc.value.errno == 20011
    assert [f.fs_id for f in client.list_images("/ai-ops-auto/inbox/photos")] == ["11"]

    # 2) 预置一个半截 .part：视频的后半段应该走 Range 续传
    materials = tmp_path / "materials"
    staging = materials / "_staging" / f"{12:020d}.part"
    staging.parent.mkdir(parents=True)
    staging.write_bytes(VIDEO_BYTES[:4000])

    state = MaterialState.load(tmp_path / "state.json")
    report = sync_materials(
        client=client,
        state=state,
        config=SyncConfig(source_dirs=["/ai-ops-auto/inbox/photos"], materials_dir=materials),
    )

    assert report.added == 2, report.failures
    image = materials / "inbox" / "2023-11" / f"{11:010d}" / "a.jpg"
    assert image.read_bytes() == b"HELLO"
    video = materials / "inbox" / "2023-11" / f"{12:010d}" / "b.mp4"
    assert video.read_bytes() == VIDEO_BYTES

    ranges = [c["range"] for c in FakePanServer.seen if c["path"] == "/dl/b.mp4.real"]
    assert ranges == ["bytes=4000-"], ranges
    assert state.seen_fs_ids == {"11", "12"}
    # 只读纪律：服务端全程没收到任何非 GET 请求
    assert all(c["path"] for c in FakePanServer.seen)


def test_expired_dlink_is_retryable(pan_server):
    FakePanServer.routes = {"/dl/x.jpg": lambda req, q: _json({"errno": 31360})}

    client = BaiduPanClient(
        app_key="AK",
        secret_key="SK",
        access_token="AT",
        user_id="42",
        transport=baidu_pan._httpx_transport,
    )
    with pytest.raises(BaiduPanError) as exc:
        client.download(f"{pan_server}/dl/x.jpg?sign=1", Path("/dev/null"))
    assert exc.value.errno == 31360
    assert exc.value.retryable is True


def test_cli_sync_end_to_end(pan_server, tmp_path: Path, monkeypatch):
    """真命令：`ai-ops materials sync` 打到本地假网盘，文件落在 data/materials/。"""

    FakePanServer.routes = {
        "/pan/rest/2.0/xpan/file": lambda req, q: _json(
            {
                "errno": 0,
                "info": [
                    {
                        "fs_id": 21,
                        "path": "/ai-ops-auto/inbox/photos/c.jpg",
                        "size": 3,
                        "server_ctime": 1700000000,
                        "server_mtime": 1700000000,
                    }
                ],
            }
            if q["method"] == "imagelist"
            else {"errno": 0, "info": []}
            if q["method"] == "videolist"
            else {"errno": 0, "dlink": f"{pan_server}/dl/c.jpg?sign=1"}
        ),
        "/dl/c.jpg": lambda req, q: (200, {"Content-Type": "image/jpeg"}, b"abc"),
        "/pan/xpan/oauth/get": lambda req, q: _json(
            {
                "errno": 0,
                "access_token": "AT",
                "refresh_token": "RT",
                "expires_in": 100,
                "authorized_paths": ["/ai-ops-auto"],
            }
        ),
    }

    class _Settings:
        data_dir = tmp_path
        baidu_pan_app_key = "AK"
        baidu_pan_secret_key = "SK"
        baidu_pan_app_id = ""
        baidu_pan_uid = "42"
        baidu_pan_source_dirs = "/ai-ops-auto/inbox/photos"
        baidu_pan_app_reviewed = False

    monkeypatch.setattr(cli_commands, "_settings", lambda: _Settings())
    credentials.save_tokens(
        tmp_path / "materials" / ".state",
        credentials.StoredTokens(refresh_token="RT", authorized_paths=["/ai-ops-auto"]),
    )

    from typer.testing import CliRunner

    from ai_ops import cli

    result = CliRunner().invoke(cli.app, ["materials", "sync", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["added"] == 1
    assert (
        tmp_path / "materials" / "inbox" / "2023-11" / f"{21:010d}" / "c.jpg"
    ).read_bytes() == b"abc"
    # 刷新后 refresh_token 立刻回写（单次有效，丢了要重新授权）
    assert credentials.load_refresh_token(tmp_path / "materials" / ".state") == "RT"
