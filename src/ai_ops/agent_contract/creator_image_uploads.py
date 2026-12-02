"""Project-scoped upload handles for images sent by the creator's client."""

from io import BytesIO

from ..content.article_images import verify_image_bytes
from ..content.workbench_media import vaulted_media
from ..core.models import Asset
from .service import AgentContractError


def store_uploaded_image(db, principal, data):
    try:
        suffix = verify_image_bytes(data)
    except ValueError as exc:
        raise AgentContractError("invalid_article_image", str(exc), status_code=422) from None
    return vaulted_media(
        db, None, BytesIO(data), suffix, kind="image", source="user_upload",
        meta={"creator_upload": principal.principal_id, "topic_id": principal.project_id},
    )


def attach_uploaded_image(db, principal, article_id, attachment_id, *, meta):
    upload = db.get(Asset, attachment_id)
    if (upload is None or upload.article_id is not None or upload.storage_kind != "agent_vault_v1"
            or upload.asset_type != "image" or upload.meta.get("topic_id") != principal.project_id
            or upload.meta.get("creator_upload") != principal.principal_id):
        raise AgentContractError("attachment_not_found", "当前项目连接没有这张已上传的图片", status_code=404)
    # Each occurrence in a different article needs its own article-bound preview URL.
    # The verified vault object is immutable and shared by content hash.
    image = Asset(
        article_id=article_id, asset_type=upload.asset_type, source=upload.source,
        local_path=upload.local_path, storage_kind=upload.storage_kind, size_bytes=upload.size_bytes,
        content_sha256=upload.content_sha256, meta=meta,
    )
    db.add(image)
    db.flush()
    return image
