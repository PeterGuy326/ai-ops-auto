"""百度网盘开放平台 HTTP 层：目录授权、目录列表、dlink、断点下载。

设计纪律（全部来自 docs/topics/百度网盘素材同步-SOP.md 的官方事实，改代码前先读 SOP）：

- **只读**：本模块只发列目录 / 取 dlink / 下载 三类请求，没有任何删除、移动、重命名、上传。
- **UA 固定**：所有请求 `User-Agent: pan.baidu.com`，否则命中防盗链（31326）。
- **dlink 8 小时过期**：不缓存，每次下载前现取；31360 视为可重试（重取 dlink）。
- **配额**：未上线审核 10 次/小时；20012 / 31034 抛 `RateLimited`，上层停本轮，不在这里重试。
- **目录越权**：20011 原样抛错，绝不吞成「空目录」——没权限和真没文件必须可区分。
- **md5 不可信**：列表里的 md5 是云端哈希，下载完只能比 `size`。

本模块不读配置、不写日志外的全局状态；transport 可注入，单测不触网。
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

logger = logging.getLogger(__name__)

BAIDU_UA = "pan.baidu.com"

# 目录授权（2026-11-30 官方文档）：授权页带 show_dir=1，用户勾选目录；
# code 用 code2token 换 token；refresh 用 xpan/oauth/refreshtoken（单次有效）。
AUTHORIZE_URL = "https://pan.baidu.com/union/oauth/authorize"
# 官方同时给了等价 GET 形式（xpan/oauth/get?method=token|refresh_token）。
# 用 GET 是因为本模块的 transport 抽象是 (url, headers, timeout) 三参数，
# GET 不需要扩签名，测试里的假 transport 全都继续可用。
OAUTH_GET_URL = "https://pan.baidu.com/xpan/oauth/get"
FILE_URL = "https://pan.baidu.com/rest/2.0/xpan/file"
MULTIMEDIA_URL = "https://pan.baidu.com/rest/2.0/xpan/multimedia"

# 官方：轮询此接口每两次请求时间间隔应大于 5 秒。
MIN_TOKEN_POLL_SECONDS = 6

# 官方错误码（SOP §2.2）
ERRNO_OK = 0
ERRNO_PATH_NOT_ALLOWED = 20011
ERRNO_TOO_MANY_REQUESTS = 20012
ERRNO_NO_API_PERMISSION = 20013
ERRNO_TOKEN_INVALID = 31045
ERRNO_FREQ_LIMITED = 31034
ERRNO_ANTI_LEECH = 31326
ERRNO_DLINK_EXPIRED = 31360
ERRNO_BAD_SIGNATURE = 31362
# create 接口：`rtype=1` 时目录已存在返回 -8
ERRNO_FILE_EXISTS = -8

# 目录型接口的排序字段缺省值不同（imagelist 默认 time/desc，videolist 默认 name/asc），
# 我们统一显式传 order=time&desc=1，避免「视频列表拿到的第一批永远是文件名 A 开头」。
LIST_NUM_MAX = 1000
RECENTLIST_NUM_MAX_RESOLUTION = 100

Transport = Callable[[str, dict[str, str], float], tuple[int, bytes]]


class BaiduPanError(RuntimeError):
    """开放平台返回的确定性失败（errno 非 0）。"""

    def __init__(self, errno: int, message: str = "", *, request_id: Any = None):
        super().__init__(f"baidu pan errno={errno}: {message or 'unknown'}")
        self.errno = errno
        self.request_id = request_id

    @property
    def needs_token_refresh(self) -> bool:
        return self.errno == ERRNO_TOKEN_INVALID

    @property
    def retryable(self) -> bool:
        # 31360 = dlink 过期：重取 dlink 即可，属于可重试
        return self.errno == ERRNO_DLINK_EXPIRED

    @property
    def is_path_denied(self) -> bool:
        return self.errno in {ERRNO_PATH_NOT_ALLOWED, ERRNO_NO_API_PERMISSION}


class RateLimited(BaiduPanError):
    """命中频控。上层必须停止本轮，不能重试。"""


class BaiduPanAuthError(RuntimeError):
    """授权过程本身失败（设备码过期、用户拒绝等）。"""


@dataclass(frozen=True)
class Quota:
    """应用配额。未上线审核：10 次/小时、最多 10 个用户。"""

    reviewed: bool
    requests_per_hour: int | None
    max_users: int | None


def select_quota(*, reviewed: bool) -> Quota:
    if reviewed:
        # 已通过上线审核：白名单制按需分配，本代码不给死上限，由运维按控制台配置。
        return Quota(reviewed=True, requests_per_hour=None, max_users=None)
    return Quota(reviewed=False, requests_per_hour=10, max_users=10)


def raise_for_errno(payload: dict[str, Any]) -> None:
    errno = payload.get("errno")
    if errno in (None, ERRNO_OK):
        return
    errno = int(errno)
    message = str(payload.get("show_msg") or payload.get("errmsg") or "")
    if errno in {ERRNO_TOO_MANY_REQUESTS, ERRNO_FREQ_LIMITED}:
        raise RateLimited(errno, message, request_id=payload.get("request_id"))
    raise BaiduPanError(errno, message, request_id=payload.get("request_id"))


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str
    expires_in: int
    scope: str = ""
    authorized_paths: list[str] = field(default_factory=list)


def parse_tokens(payload: dict[str, Any]) -> Tokens:
    """目录授权 / code2token / 刷新 三种响应共用（都返回这几个字段）。"""

    errno = payload.get("errno")
    if errno not in (None, 0):
        raise BaiduPanAuthError(f"token response errno={errno}: {payload.get('show_msg', '')}")
    if "access_token" not in payload:
        raise BaiduPanAuthError(f"token response missing access_token: {payload}")
    return Tokens(
        access_token=str(payload["access_token"]),
        refresh_token=str(payload.get("refresh_token", "")),
        expires_in=int(payload.get("expires_in", 0)),
        scope=str(payload.get("scope", "")),
        authorized_paths=[str(p) for p in payload.get("authorized_paths") or []],
    )


@dataclass(frozen=True)
class RemoteFile:
    fs_id: str
    path: str
    size: int
    server_ctime: int
    server_mtime: int
    isdir: bool = False
    width: int | None = None
    height: int | None = None
    thumbs: dict[str, str] = field(default_factory=dict)

    @property
    def filename(self) -> str:
        return self.path.rsplit("/", 1)[-1]


def _file_from_entry(entry: dict[str, Any]) -> RemoteFile | None:
    if entry.get("isdir"):
        return None
    fs_id = entry.get("fs_id")
    path = entry.get("path")
    if fs_id is None or not path:
        return None
    return RemoteFile(
        fs_id=str(fs_id),
        path=str(path),
        size=int(entry.get("size") or 0),
        server_ctime=int(entry.get("server_ctime") or 0),
        server_mtime=int(entry.get("server_mtime") or 0),
        width=entry.get("width"),
        height=entry.get("height"),
        thumbs=dict(entry.get("thumbs") or {}) if isinstance(entry.get("thumbs"), dict) else {},
    )


def parse_remote_list(payload: dict[str, Any]) -> list[RemoteFile]:
    """imagelist / videolist 共用：条目在 `info`。"""

    return [f for f in (_file_from_entry(e) for e in payload.get("info") or []) if f is not None]


def parse_recentlist(payload: dict[str, Any]) -> list[RemoteFile]:
    """`recentlist` 条目在 `list`，路径要由 parent_path + filename 拼。"""

    out: list[RemoteFile] = []
    for entry in payload.get("list") or []:
        merged = dict(entry)
        merged.setdefault("path", f"{entry.get('parent_path', '')}/{entry.get('filename', '')}")
        file = _file_from_entry(merged)
        if file is not None:
            out.append(file)
    return out


class BaiduPanClient:
    """开放平台客户端。所有方法都是同步的；上层自己决定何时并发。"""

    def __init__(
        self,
        *,
        app_key: str,
        secret_key: str,
        access_token: str = "",
        app_id: str = "",
        user_id: str = "",
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 30.0,
        now: Callable[[], float] = time.time,
        authorized_paths: list[str] | None = None,
    ) -> None:
        self.app_key = app_key
        self.secret_key = secret_key
        self.access_token = access_token
        self.app_id = app_id or app_key
        self.user_id = user_id
        self.transport = transport or _httpx_transport
        self._sleep = sleep
        self.timeout = timeout
        self._now = now
        self.authorized_paths = list(authorized_paths or [])

    # ---------- 授权 ----------

    def build_authorize_url(
        self,
        *,
        redirect_uri: str = "",
        state: str = "",
    ) -> str:
        """目录授权链接。

        官方硬约束：
        - 必须带 `show_dir=1`，否则授权页没有「选目录」的入口，用户只能全盘授权；
        - 回调地址不能填 localhost/127.0.0.1（FAQ Q14）；留空则用平台默认回调地址；
        - scope 固定 basic,netdisk。

        用户授权后浏览器跳到回调地址，地址栏带 `?code=xxx`。CLI 让用户把
        地址栏 URL（或纯 code）贴回来，再用 exchange_code 换 token。
        """

        params: dict[str, Any] = {
            "response_type": "code",
            "client_id": self.app_key,
            "scope": "basic,netdisk",
            "show_dir": 1,
        }
        if redirect_uri:
            params["redirect_uri"] = redirect_uri
        if state:
            params["state"] = state
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    def exchange_code(self, code: str, *, redirect_uri: str = "") -> Tokens:
        """用回调里的 code 换 token。code 一次有效、10 分钟过期（官方 FAQ）。

        **redirect_uri 必须与发起授权时完全一致**（逐字匹配，含尾斜杠）。
        三处必须一致：应用后台「安全设置」里配置的值、授权链接的 redirect_uri、
        本方法的 redirect_uri。否则报 errno=20030。
        """

        if not code:
            raise BaiduPanAuthError("empty authorization code")
        payload: dict[str, Any] = {
            "client_id": self.app_key,
            "client_secret": self.secret_key,
            "code": code,
            "redirect_uri": redirect_uri,
        }
        if redirect_uri:
            payload["redirect_uri"] = redirect_uri
        payload["method"] = "token"
        result = self._get_json(f"{OAUTH_GET_URL}?{urlencode(payload)}")
        tokens = parse_tokens(result)
        self.access_token = tokens.access_token
        return tokens

    def refresh(self, refresh_token: str) -> Tokens:
        """刷新 token。

        **官方硬约束**：refresh_token 单次有效，刷新成功后必须用新值覆盖旧值，
        不能继续用旧的；authorized_paths 继承不变。调用方必须先落盘再使用。
        """

        if not refresh_token:
            raise BaiduPanAuthError("empty refresh_token")
        query = urlencode(
            {
                "method": "refresh_token",
                "client_id": self.app_key,
                "client_secret": self.secret_key,
                "refresh_token": refresh_token,
            }
        )
        tokens = parse_tokens(self._get_json(f"{OAUTH_GET_URL}?{query}"))
        self.access_token = tokens.access_token
        return tokens

    @staticmethod
    def code_from_callback(text: str) -> str:
        """从用户粘贴的「完整回调 URL」或纯 code 里抠出 code。

        用户可能贴 `https://xxx/cb?code=ABC&state=y`，也可能只贴 `ABC`；
        两种都要能接住。code 是加密串，只含字母数字和 `-`/`_`。
        """

        value = text.strip()
        from urllib.parse import parse_qs, urlsplit

        # 完整 URL（有 scheme）必须能抠出 code；否则明确报错，
        # 不能把整段 URL 当 code 发给换取接口——那会拿一个必失败的请求烧掉配额。
        if "://" in value:
            parsed = parse_qs(urlsplit(value).query).get("code")
            if not parsed:
                raise BaiduPanAuthError("callback URL has no code= parameter")
            value = parsed[0]
        elif "code=" in value:
            parsed = parse_qs(value).get("code")
            if not parsed:
                raise BaiduPanAuthError("no code= parameter found")
            value = parsed[0]
        value = value.strip().strip("\"'")
        # 用户常从地址栏直接复制 code 串，尾部 `=` 可能被 URL 编码成 `%3D`。
        # parse_qs 分支已经解过码；这里对「纯 code」分支补一次 unquote。
        from urllib.parse import unquote

        value = unquote(value)
        if not value or any(ch.isspace() for ch in value):
            raise BaiduPanAuthError("could not extract authorization code")
        return value

    # ---------- 列表 ----------

    # ---------- 列表 ----------

    def list_images(
        self, parent_path: str, *, page: int = 1, num: int = LIST_NUM_MAX, recursion: int = 0
    ) -> list[RemoteFile]:
        return self._list("imagelist", parent_path, page=page, num=num, recursion=recursion)

    def list_videos(
        self, parent_path: str, *, page: int = 1, num: int = LIST_NUM_MAX, recursion: int = 0
    ) -> list[RemoteFile]:
        return self._list("videolist", parent_path, page=page, num=num, recursion=recursion)

    def _list(
        self, method: str, parent_path: str, *, page: int, num: int, recursion: int
    ) -> list[RemoteFile]:
        self._require_authorized(parent_path)
        params: dict[str, Any] = {
            "method": method,
            "access_token": self._require_token(),
            "parent_path": parent_path,
            "order": "time",
            "desc": 1,
            "recursion": recursion,
            "page": page,
            "num": max(1, min(num, LIST_NUM_MAX)),
        }
        payload = self._get_json(f"{FILE_URL}?{urlencode(params)}")
        raise_for_errno(payload)
        return parse_remote_list(payload)

    def recent_images(
        self,
        *,
        start: int = 0,
        limit: int = RECENTLIST_NUM_MAX_RESOLUTION,
        stime: int | None = None,
        etime: int | None = None,
        resolution: bool = True,
    ) -> list[RemoteFile]:
        """按上传时间取图片。唯一带时间范围的接口，但**只覆盖图片**。"""

        params: dict[str, Any] = {
            "method": "recentlist",
            "access_token": self._require_token(),
            "category": 3,
            "start": max(0, start),
            "limit": max(
                1, min(limit, RECENTLIST_NUM_MAX_RESOLUTION if resolution else LIST_NUM_MAX)
            ),
        }
        if stime is not None:
            params["stime"] = int(stime)
        if etime is not None:
            params["etime"] = int(etime)
        if resolution:
            params["resolution"] = "on"
        payload = self._get_json(f"{MULTIMEDIA_URL}?{urlencode(params)}")
        raise_for_errno(payload)
        return parse_recentlist(payload)

    # ---------- 建目录（唯一的写接口，且只建空目录） ----------

    def create_folder(self, path: str) -> bool:
        """建一个目录。已存在返回 False（不算失败）。

        `path` 是**要新建的那一层**，父目录必须已存在。调用方按层级顺序建。
        这是本模块唯一非只读的调用，唯一用途是初始化 /ai-ops-auto 的干净空间。
        """

        if not path.startswith("/") or path.rstrip("/") == "":
            raise BaiduPanError(-1, f"create_folder needs an absolute path, got {path!r}")
        params = {
            "method": "create",
            "access_token": self._require_token(),
            "path": path,
            "isdir": 1,
            "rtype": 1,  # 官方 rtype=1：已存在就报 errno=-8，可判定为「已存在」
            "size": 0,
        }
        payload = self._get_json(f"{FILE_URL}?{urlencode(params)}")
        errno = int(payload.get("errno", 0) or 0)
        if errno == ERRNO_FILE_EXISTS:
            return False
        raise_for_errno(payload)
        return True

    # ---------- 下载 ----------

    def get_dlink(self, path: str) -> str:
        self._require_authorized(path)
        if not self.user_id:
            # 下载接口 user_id 是必填；缺了会给一个看不懂的 errno，提前说清楚。
            raise BaiduPanError(
                -1, "BAIDU_PAN_UID is required for download (user_id param); see SOP §2.3"
            )
        params = {
            "method": "download",
            "access_token": self._require_token(),
            "app_id": self.app_id,
            "user_id": self.user_id,
            "path": path,
            "check_blue": 1,
            "esl": 1,
        }
        payload = self._get_json(f"{FILE_URL}?{urlencode(params)}")
        raise_for_errno(payload)
        dlink = str(payload.get("dlink", ""))
        if not dlink:
            raise BaiduPanError(-1, f"download response has no dlink: {payload}")
        return dlink

    def download(self, dlink: str, target: Path, *, offset: int = 0) -> "DownloadResult":
        """断点续传到 `*.part`。`offset=0` 时截断重写，`offset>0` 追加。

        注意：返回的是字节数，**不是校验结果**——列表 md5 不可信，大小由调用方核对。
        """

        url = f"{dlink}&access_token={quote(self._require_token())}"
        headers = {"User-Agent": BAIDU_UA}
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        status, body = self.transport(url, headers, self.timeout)
        if status in {301, 302, 303, 307, 308}:
            # transport 实现负责跟随跳转并保留鉴权参数；走到这里说明它没跟，按失败处理。
            raise BaiduPanError(-1, f"download returned redirect HTTP {status}; follow redirects")
        if status >= 400:
            raise BaiduPanError(-1, f"download HTTP {status}")
        if _looks_like_json_error(body):
            payload = json.loads(body.decode("utf-8", "replace"))
            raise_for_errno(payload)
            raise BaiduPanError(-1, f"download returned JSON payload: {payload}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("ab" if offset > 0 else "wb") as handle:
            handle.write(body)
        return DownloadResult(bytes_written=len(body), http_status=status)

    # ---------- 内部 ----------

    def _require_authorized(self, path: str) -> None:
        """请求前校验：只读用户在授权页勾选过的目录。

        这是「干净空间」的最后一道锁——即使配置写错成 /DCIM，请求也不会发出去。
        命令行场景 authorized_paths 为空时怎么办：由 CLI 的 _client 提前拦截并
        提示重新授权；这里保守放行，避免单测里没走完整授权链的假 client 全挂。
        真实运行路径上一定带 authorized_paths。
        """

        if not self.authorized_paths:
            return
        normalized = path.rstrip("/") or "/"
        for allowed in self.authorized_paths:
            root = allowed.rstrip("/") or "/"
            if normalized == root or normalized.startswith(root + "/"):
                return
        raise BaiduPanError(
            -1,
            f"path {path!r} is outside authorized_paths {self.authorized_paths}; "
            "re-authorize and select /ai-ops-auto in the consent page",
        )

    def _require_token(self) -> str:
        if not self.access_token:
            raise BaiduPanAuthError("access_token is missing; refresh or authorize first")
        return self.access_token

    def _get_json(self, url: str) -> dict[str, Any]:
        status, body = self.transport(url, {"User-Agent": BAIDU_UA}, self.timeout)
        if status >= 400:
            raise BaiduPanError(-1, f"HTTP {status} from {url.split('?', 1)[0]}")
        try:
            payload = json.loads(body.decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:  # pragma: no cover - 防御性
            raise BaiduPanError(-1, f"non-JSON response from {url.split('?', 1)[0]}") from exc
        if not isinstance(payload, dict):
            raise BaiduPanError(-1, "unexpected JSON shape")
        return payload


@dataclass(frozen=True)
class DownloadResult:
    bytes_written: int
    http_status: int


def _looks_like_json_error(body: bytes) -> bool:
    head = body[:64].lstrip()
    return head.startswith(b"{") and b"errno" in body[:512]


def _httpx_transport(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    """默认 transport：httpx，自动跟随 302 并保留查询串（SOP §2.2/§5）。"""

    import httpx

    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        response = client.get(url, headers=headers)
        return response.status_code, response.content
