"""Resolve Markdown image occurrences without reserializing the author's manuscript."""

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import PureWindowsPath
import re
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.rules_inline import image as parse_image


MAX_ARTICLE_IMAGE_BYTES = 8 * 1024 * 1024
MAX_ARTICLE_IMAGES_BYTES = 16 * 1024 * 1024
MAX_ARTICLE_IMAGES = 20


@dataclass(frozen=True)
class _Image:
    path: str
    start: int
    end: int
    title: str


def _track_image(state, silent):
    """Keep the source span after the alt label, including for reference-style images."""
    start = state.pos
    if not parse_image(state, silent):
        return False
    if not silent:
        token = state.tokens[-1]
        # The image rule keeps the original alt label in token.content.
        token.meta["destination_span"] = (start + 3 + len(token.content), state.pos)
    return True


def _local_path(href):
    url = urlsplit(href)
    if url.scheme.lower() in {"https", "http"} or href.startswith("//"):
        return None
    path = unquote(url.path)
    if (not path or url.scheme or PureWindowsPath(path).anchor or
            any(ord(char) < 32 for char in path)):
        raise ValueError(f"正文配图需要相对路径：{href[:200]}")
    return path


def _images(text):
    if "![" not in text:
        return []
    # Parse pipe-delimited rows as inline Markdown. A GFM table block tokenizer
    # removes the escaped pipes and cell boundaries needed for source offsets.
    md = MarkdownIt("commonmark")
    md.inline.ruler.at("image", _track_image)
    # Look up source positions within each inline block. Markdown strips blockquote
    # and list prefixes before invoking inline rules.
    lines = text.split("\n")
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)
    cursors = {}
    images = []
    for block in md.parse(text):
        if block.type != "inline" or not block.map:
            continue
        line_no, stop = block.map
        source_lines = []
        inline_starts = []
        inline_offset = 0
        image_tokens = [t for t in block.children or [] if t.type == "image"]
        if not image_tokens:
            continue
        for line in block.content.split("\n"):
            while line_no < stop:
                col = lines[line_no].find(line, cursors.get(line_no, 0))
                if col >= 0:
                    break
                line_no += 1
            if line_no >= stop:
                raise ValueError("无法定位正文中的配图，请检查对应段落的 Markdown 格式")
            source_lines.append(offsets[line_no] + col)
            inline_starts.append(inline_offset)
            inline_offset += len(line) + 1
            cursors[line_no] = col + len(line)
            line_no += 1

        def source_end(index):
            line = bisect_right(inline_starts, index - 1) - 1
            return source_lines[line] + index - inline_starts[line]

        for token in image_tokens:
            path = _local_path(token.attrs["src"])
            if path is not None:
                start, end = token.meta["destination_span"]
                images.append(_Image(path, source_end(start), source_end(end),
                                     token.attrs.get("title", "")))
    return images


def local_image_paths(text: str) -> list[str]:
    """Return each referenced local file once, in the order it first appears."""
    return list(dict.fromkeys(image.path for image in _images(text)))


def rewrite_local_images(text: str, urls: dict[str, str]) -> str:
    parts = []
    previous = 0
    for image in _images(text):
        url = urls[image.path]
        title = re.sub(r'([\\"])', r'\\\1', image.title)
        suffix = f' "{title}"' if title else ""
        parts.extend((text[previous:image.start], f"({url}{suffix})"))
        previous = image.end
    parts.append(text[previous:])
    return "".join(parts)
