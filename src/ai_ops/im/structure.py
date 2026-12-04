"""Describe format and placement without sending reference prose to a writer."""

import re

from markdown_it import MarkdownIt

_markdown = MarkdownIt()


def opening_style(text: str) -> str:
    if not text:
        return "无"
    if re.search(r"[？?]", text.split("。", 1)[0]):
        return "提问"
    if text.lstrip().startswith(("“", "「", '"', ">")):
        return "引语"
    if re.search(r"\d+(?:%|％|万|亿|倍|人|年|月|日)", text.split("。", 1)[0]):
        return "数据或时间"
    return "陈述"


def markdown_structure(body: str, *, plain_lines: bool = False) -> dict:
    if plain_lines:
        body = "\n\n".join(line for line in body.splitlines() if line.strip())
    headings, lengths, positions = [], [], []
    opening = ""
    kind = ""
    for token in _markdown.parse(body):
        if token.type == "heading_open":
            kind = token.tag
        elif token.type == "paragraph_open":
            kind = "paragraph"
        elif token.type == "inline":
            children = token.children or []
            text = "".join(child.content if child.type in {"text", "code_inline"} else " "
                           if child.type in {"softbreak", "hardbreak"} else "" for child in children).strip()
            if kind == "paragraph" and text:
                opening = opening or text[:280]
                lengths.append(len(text))
            elif kind.startswith("h") and text:
                headings.append({"level": int(kind[1]), "text": text[:160]})
            positions.extend([len(lengths)] * sum(child.type == "image" for child in children))
    return {
        "headings": headings[:30], "paragraph_lengths": lengths[:1000], "opening": opening,
        "opening_style": opening_style(opening), "image_positions": positions[:100],
        "inline_image_count": len(positions),
    }
