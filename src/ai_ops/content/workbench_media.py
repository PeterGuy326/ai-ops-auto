"""Copy an uploaded or locally rendered stream to the approved asset store."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..agent_contract.assets import AssetTooLargeError, import_asset_to_vault
from ..config import settings
from ..core.models import Asset


def vaulted_media(db, article_id, stream, suffix, *, kind, source, meta):
    limit = settings.agent_asset_max_bytes
    if os.name == "nt":
        from ..agent_contract.windows_media import store_stream

        item = store_stream(
            stream, suffix, vault_root=settings.agent_asset_vault_root, max_bytes=limit
        )
    else:
        root = Path(settings.agent_asset_import_root)
        root.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=root, suffix=suffix) as incoming:
            total = 0
            while chunk := stream.read(1024 * 1024):
                total += len(chunk)
                if total > limit:
                    raise AssetTooLargeError("素材超过大小限制")
                incoming.write(chunk)
            incoming.flush()
            item = import_asset_to_vault(
                incoming.name,
                import_root=root,
                vault_root=settings.agent_asset_vault_root,
                max_bytes=limit,
            )
    row = Asset(
        article_id=article_id,
        asset_type=kind,
        source=source,
        local_path=str(item.vault_path),
        storage_kind="agent_vault_v1",
        content_sha256=item.sha256,
        size_bytes=item.size_bytes,
        meta=meta,
    )
    db.add(row)
    db.flush()
    return row
