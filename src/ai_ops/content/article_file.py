"""Prepare the author-supplied text of an attachment for the content library."""

from pathlib import PurePath
import re

import yaml


def manuscript_text(filename: str, text: str, title: str | None):
    body = text.removeprefix("\ufeff").replace("\r\n", "\n")
    name = PurePath(filename)
    if name.suffix.lower() in {".md", ".markdown"}:
        header = re.match(r"\A---[ \t]*\n(.*?)^(?:---|\.\.\.)[ \t]*(?:\n|$)", body, re.M | re.S)
        if header and re.search(r"^[\w-]+:", header[1], re.M):
            if len(header[1]) > 16384:
                raise ValueError("Markdown 文件属性过长")
            try:
                fields = yaml.safe_load(header[1])
            except (yaml.YAMLError, RecursionError, ValueError):
                raise ValueError("无法解析 Markdown 文件属性") from None
            if isinstance(fields, dict):
                if isinstance(fields.get("title"), str):
                    title = title or fields["title"].strip()
                body = body[header.end():]
    heading = re.match(r"\A\s*# [ \t]*([^\n]+)(?:\n|$)", body)
    if heading and (not title or heading[1].strip() == title):
        title = heading[1].strip()
        body = body[heading.end():].lstrip("\n")
    title = title or name.stem
    if not body.strip() or len(title) > 256:
        raise ValueError("请检查文章正文和标题，标题上限为 256 字")
    return title, body
