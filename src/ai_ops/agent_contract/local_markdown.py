"""Read an author-selected manuscript beside a local stdio MCP client."""

import os
from pathlib import Path, PureWindowsPath

from ..content.article_file import manuscript_text
from ..content.article_images import verify_image_bytes
from ..content.markdown_images import (
    MAX_ARTICLE_IMAGE_BYTES, MAX_ARTICLE_IMAGES, MAX_ARTICLE_IMAGES_BYTES, local_image_paths,
)
from .assets import AssetVaultError, AssetTooLargeError, _UnsafePathError, _open_regular_beneath
from .client import AgentContractClient, ClientError
from .creation_schemas import ArticleFileRequest
from .schemas import MAX_STAGE_BODY_BYTES


def _read_file(root: Path, relative: Path, limit: int) -> bytes:
    """Open and retain a regular-file handle without following redirected path components."""
    label = relative.as_posix()[:350]
    try:
        if os.name == "nt":
            from .windows_media import import_reader

            with import_reader(relative, root, limit) as (stream, _, _):
                data = stream.read(limit + 1)
        else:
            full = root / relative
            anchor = Path(full.anchor)
            fd, info = _open_regular_beneath(anchor, full.relative_to(anchor))
            with os.fdopen(fd, "rb") as stream:
                if info.st_size > limit:
                    raise AssetTooLargeError()
                data = stream.read(limit + 1)
        if len(data) > limit:
            raise AssetTooLargeError()
        return data
    except AssetTooLargeError:
        raise ClientError("file_too_large", f"文件或本次导入的图片总量超过上限：{label}") from None
    except (OSError, AssetVaultError, _UnsafePathError):
        raise ClientError("local_file_unavailable", f"找不到或无法读取本地普通文件：{label}") from None


def local_article_request(client: AgentContractClient, topic_id: int, path: str, title: str | None):
    source = Path(path)
    if (not source.is_absolute() or not source.name or ".." in source.parts
            or source.suffix.lower() not in {".md", ".markdown"}
            or PureWindowsPath(path).drive.startswith("\\\\")
            or path.startswith(("//", "\\\\"))):
        raise ClientError("invalid_article_path", "请提供作者指定的本机 Markdown 文件绝对路径")
    try:
        text = _read_file(source.parent, Path(source.name), MAX_STAGE_BODY_BYTES).decode("utf-8-sig")
        _, body = manuscript_text(source.name, text, title)
        paths = local_image_paths(body)
    except UnicodeDecodeError:
        raise ClientError("invalid_article_file", "Markdown 文件需要使用 UTF-8 编码") from None
    except ValueError as exc:
        raise ClientError("invalid_article_file", str(exc)[:900]) from None
    if len(paths) > MAX_ARTICLE_IMAGES:
        raise ClientError("too_many_images", f"单篇稿件最多可导入 {MAX_ARTICLE_IMAGES} 张正文图片")

    # Preflight the complete bundle before making the first network write.
    images = {}
    remaining = MAX_ARTICLE_IMAGES_BYTES
    for ref in paths:
        relative = Path(ref)
        windows_path = PureWindowsPath(ref)
        if (windows_path.anchor or relative.anchor or ".." in windows_path.parts
                or any(":" in part for part in windows_path.parts)
                or relative.suffix.lower() not in {".png", ".jpg", ".jpeg"}):
            raise ClientError("invalid_image_path", f"请使用文章所在目录内的 PNG 或 JPEG 相对路径：{ref[:350]}")
        data = _read_file(source.parent, relative, min(remaining, MAX_ARTICLE_IMAGE_BYTES))
        try:
            verify_image_bytes(data)
        except ValueError as exc:
            raise ClientError("invalid_image", f"{str(exc)[:350]}：{ref[:350]}") from None
        images[ref] = data
        remaining -= len(data)
    attachments = [{"path": ref, "attachment_id": client.upload_article_image(topic_id, data).attachment_id}
                   for ref, data in images.items()]
    return ArticleFileRequest(topic_id=topic_id, filename=source.name, title=title, text=text, images=attachments)
