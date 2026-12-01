from io import BytesIO

import httpx
import pytest

from ai_ops.publishers.douyin_open_api import DouyinOpenApiPublisher
from ai_ops.publishers.kuaishou_open_api import KuaishouOpenApiPublisher
from ai_ops.publishers.tiktok_inbox import CHUNK, InboxUnavailable, TikTokInbox
from ai_ops.publishers.youtube_cli import YoutubeUploaderPublisher


@pytest.mark.parametrize("wrong", [False, True])
async def test_youtube_checks_video_identity_and_preserves_hidden_counts(wrong):
    def handler(req):
        assert req.method == "GET" and req.url.params["id"] == "one-video"
        assert req.headers["X-Goog-Api-Key"] == "read-key" and "read-key" not in str(req.url)
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "other" if wrong else "one-video",
                        "statistics": {"viewCount": "0", "commentCount": "12"},
                    }
                ]
            },
        )

    reply = await YoutubeUploaderPublisher(transport=httpx.MockTransport(handler)).collect_metrics(
        "one-video", "https://unused.invalid", {"youtube_data_api_key": "read-key"}
    )
    if wrong:
        assert reply["skipped"]
    else:
        assert (reply["views"], reply["comments"], reply["likes"], reply["shares"]) == (
            0,
            12,
            None,
            None,
        )


async def test_kuaishou_requires_returned_photo_id_and_released_video():
    body = {
        "video_info": {
            "photo_id": "testwork",
            "view_count": 2,
            "like_count": 0,
            "comment_count": 1,
        },
        "result": 1,
    }

    def handler(req):
        assert (
            req.method == "GET"
            and req.url.path == "/openapi/photo/info"
            and req.url.params["photo_id"] == "testwork"
        )
        return httpx.Response(200, json=body)

    pub = KuaishouOpenApiPublisher(transport=httpx.MockTransport(handler))

    async def read():
        return await pub.collect_metrics(
            "testwork", None, {"app_id": "app", "access_token": "access"}
        )

    assert (await read())["shares"] is None
    body["video_info"]["pending"] = True
    assert (await read())["skipped"]
    body["video_info"].update(pending=False, photo_id="otherwork")
    assert (await read())["skipped"]


async def test_douyin_returns_official_last_daily_totals():
    def handler(req):
        assert req.url.path == "/data/external/item/base/" and req.url.params["item_id"] == "a+/="
        assert req.headers["access-token"] == "access"
        return httpx.Response(
            200,
            json={
                "data": {
                    "error_code": 0,
                    "result": {
                        "total_play": 100,
                        "total_comment": 0,
                        "total_share": 3,
                        "total_like": 7,
                    },
                }
            },
        )

    pub = DouyinOpenApiPublisher(transport=httpx.MockTransport(handler))
    result = await pub.collect_metrics("a+/=", None, {"open_id": "u", "access_token": "access"})
    assert result["views"] == 100 and result["raw"]["reporting_period"] == "daily_refresh"


async def test_tiktok_inbox_upload_checks_identity_and_confirms_inbox_only():
    import json

    requests = []
    content = b"a" * (2 * CHUNK + 10)
    signed = "https://open-upload.tiktokapis.com/video/?upload_token=presigned"

    def handler(req):
        requests.append(req.url.path)
        if req.method == "PUT":
            assert "authorization" not in req.headers
            if req.headers["content-range"].startswith("bytes 0-"):
                assert len(req.content) == CHUNK
                return httpx.Response(206)
            assert len(req.content) == CHUNK + 10
            return httpx.Response(201)
        assert req.headers["authorization"] == "Bearer secret"
        if req.url.path.endswith("user/info/"):
            data = {"user": {"open_id": "owner"}}
        elif req.url.path.endswith("inbox/video/init/"):
            assert json.loads(req.content)["source_info"]["total_chunk_count"] == 2
            data = {"publish_id": "v_inbox_file~123", "upload_url": signed}
        else:
            assert req.url.path.endswith("status/fetch/")
            data = {"status": "SEND_TO_USER_INBOX"}
        return httpx.Response(200, json={"error": {"code": "ok"}, "data": data})

    client = TikTokInbox(httpx.MockTransport(handler))
    auth = {"tiktok_open_id": "owner", "tiktok_access_token": "secret"}
    await client.verify_account(auth)
    transfer, url = await client.initialize(auth, len(content))
    await client.upload(BytesIO(content), len(content), url)
    assert await client.status(auth, transfer) == "inbox"
    with pytest.raises(InboxUnavailable):
        await client.upload(BytesIO(content), len(content), "https://unknown.example/video")
    assert len(requests) == 5
