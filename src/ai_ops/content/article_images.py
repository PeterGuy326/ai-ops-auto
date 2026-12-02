"""Validate the bytes stored for uploaded manuscript images."""

from io import BytesIO
import warnings

from PIL import Image

from .markdown_images import MAX_ARTICLE_IMAGE_BYTES


def verify_image_bytes(data: bytes) -> str:
    if not 0 < len(data) <= MAX_ARTICLE_IMAGE_BYTES:
        raise ValueError("正文配图大小应在 8 MiB 以内")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as image:
                suffix = ".jpg" if image.format == "JPEG" else ".png"
                image.verify()
            # verify() alone does not check JPEG pixel data for truncation.
            with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as image:
                image.load()
        return suffix
    except (OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValueError("请提供完整、可读取的 JPG 或 PNG 配图") from None
