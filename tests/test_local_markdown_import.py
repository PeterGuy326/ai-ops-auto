from io import BytesIO

from mcp import Client
from PIL import Image
import pytest

from ai_ops.agent_contract import mcp_server
from ai_ops.agent_contract.creation_schemas import CreatedDraft, UploadedArticleImage


@pytest.mark.asyncio
async def test_stdio_local_images_travel_as_binary_without_paths_or_image_bytes_in_manifest(
    monkeypatch, tmp_path,
):
    uploads, drafts = [], []
    monkeypatch.setenv("AI_OPS_TOKEN", "local-fixture")

    class MockClient:
        def __init__(self, **_):
            pass

        def upload_article_image(self, topic_id, data):
            assert topic_id == 3
            uploads.append(data)
            return UploadedArticleImage(attachment_id=uploads.index(data) + 1)

        def import_article_file(self, request, key):
            drafts.append((request.model_dump(), key))
            return CreatedDraft(content_id=1, state="draft", created_at="2026-12-02T12:00:00Z",
                                content_digest="0" * 64, edit_url="/edit")

        def close(self):
            pass

    monkeypatch.setattr(mcp_server, "AgentContractClient", MockClient)
    source = tmp_path / "文章.md"
    source.write_text("# 标题\n\n![首图](a/same.png)\n\n`![样例](skip.png)`\n\n![副图](b/same.png)",
                      encoding="utf-8")
    png = BytesIO()
    Image.new("RGB", (5, 4)).save(png, format="PNG")
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
    (tmp_path / "a/same.png").write_bytes(png.getvalue())
    args = {"topic_id": 3, "path": str(source)}
    async with Client(mcp_server.creator_server) as agent:
        missing = await agent.call_tool("import_local_markdown", args)
        assert missing.is_error and "b/same.png" in missing.structured_content["error"]["message"]
        assert not uploads and not drafts
        second = BytesIO()
        Image.new("RGB", (4, 3)).save(second, format="PNG")
        (tmp_path / "b/same.png").write_bytes(second.getvalue())
        for _ in range(2):
            result = await agent.call_tool("import_local_markdown", args)
            assert not result.is_error, result.structured_content
            assert result.structured_content["content_id"] == 1
        assert uploads[:2] == [png.getvalue(), second.getvalue()]
        assert drafts[0] == drafts[1]
        assert drafts[0][0]["images"] == [{"path": "a/same.png", "attachment_id": 1},
                                          {"path": "b/same.png", "attachment_id": 2}]
        assert drafts[0][0]["filename"] == source.name
        source.write_text("# 标题\n\n![图](../outside.png)", encoding="utf-8")
        refused = await agent.call_tool("import_local_markdown", args)
        assert refused.is_error and len(uploads) == 4
