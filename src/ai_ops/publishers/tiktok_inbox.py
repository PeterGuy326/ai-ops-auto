"""Upload to a creator's TikTok editing inbox using the official video.upload permission."""

import re
from urllib.parse import urlsplit

import httpx

from ..observability.structured_logging import cap_httpx_logger

BASE = "https://open.tiktokapis.com/v2"
CHUNK = 8 * 1024 * 1024


class InboxUnavailable(ValueError):
    """The transfer outcome could not be verified."""


class InboxRejected(ValueError):
    """The platform explicitly rejected initialization before issuing a transfer."""


class TikTokInbox:
    def __init__(self, transport=None):
        self.transport = transport

    def client(self):
        cap_httpx_logger()  # Upload URLs contain a short-lived token in their query.
        return httpx.AsyncClient(timeout=30, follow_redirects=False, transport=self.transport)

    async def call(self, method, endpoint, credential, **kwargs):
        try:
            async with self.client() as client:
                response = await client.request(
                    method,
                    BASE + endpoint,
                    headers={"Authorization": "Bearer " + credential["tiktok_access_token"]},
                    **kwargs,
                )
                payload = response.json()
        except (KeyError, TypeError, httpx.HTTPError, ValueError):
            raise InboxUnavailable("无法核实 TikTok 回执") from None
        if not isinstance(payload, dict):
            raise InboxUnavailable("TikTok 返回了无法核实的回执")
        error = payload.get("error")
        if isinstance(error, dict) and error.get("code") not in (None, "ok"):
            if response.status_code < 500:
                raise InboxRejected("TikTok 拒绝请求，请核对账号权限和待处理草稿数")
        if (
            response.status_code != 200
            or not isinstance(error, dict)
            or error.get("code") != "ok"
            or not isinstance(payload.get("data"), dict)
        ):
            raise InboxUnavailable("无法确认 TikTok 是否已接收请求")
        return payload["data"]

    async def verify_account(self, credential):
        expected = credential.get("tiktok_open_id")
        if not expected or not credential.get("tiktok_access_token"):
            raise InboxRejected("请为本项目账号配置 TikTok 用户授权和 open_id")
        data = await self.call("GET", "/user/info/", credential, params={"fields": "open_id"})
        if not isinstance(data.get("user"), dict) or data["user"].get("open_id") != expected:
            raise InboxRejected("授权身份和账号配置的 TikTok open_id 不一致")

    async def initialize(self, credential, size):
        chunk_size = min(CHUNK, size)
        count = size // chunk_size
        data = await self.call(
            "POST",
            "/post/publish/inbox/video/init/",
            credential,
            json={
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": size,
                    "chunk_size": chunk_size,
                    "total_chunk_count": count,
                }
            },
        )
        transfer_id = data.get("publish_id")
        if not isinstance(transfer_id, str) or not re.fullmatch(
            r"[\w~.:-]{1,192}", transfer_id, re.ASCII
        ):
            raise InboxUnavailable("缺少有效的 TikTok 传输编号")
        return transfer_id, data.get("upload_url")

    async def upload(self, handle, size, url):
        try:
            dest = urlsplit(url)
            safe_url = (
                dest.scheme == "https"
                and dest.hostname == "open-upload.tiktokapis.com"
                and not dest.username
                and not dest.password
                and dest.port in (None, 443)
                and not dest.fragment
            )
        except (ValueError, TypeError, AttributeError):
            safe_url = False
        if not safe_url:
            raise InboxUnavailable("未收到受支持的 TikTok 上传地址")
        chunk = min(size, CHUNK)
        count = size // chunk
        async with self.client() as client:
            start = 0
            for part in range(count):
                last = part == count - 1
                length = size - start if last else chunk
                body = handle.read(length)
                if len(body) != length:
                    raise InboxUnavailable("视频文件的内容已变化")
                try:
                    response = await client.put(
                        url,
                        content=body,
                        headers={
                            "Content-Type": "video/mp4",
                            "Content-Range": f"bytes {start}-{start + length - 1}/{size}",
                        },
                    )
                except httpx.HTTPError:
                    raise InboxUnavailable("TikTok 未能确认上传，请查询传输状态") from None
                if response.status_code != (201 if last else 206):
                    raise InboxUnavailable("TikTok 未能确认上传，请查询传输状态")
                start += length

    async def status(self, credential, transfer_id):
        data = await self.call(
            "POST", "/post/publish/status/fetch/", credential, json={"publish_id": transfer_id}
        )
        return {
            "PROCESSING_UPLOAD": "processing",
            "PROCESSING_DOWNLOAD": "processing",
            "SEND_TO_USER_INBOX": "inbox",
            "PUBLISH_COMPLETE": "creator_finished",
            "FAILED": "failed",
        }.get(data.get("status"), "unknown")
