"""Check a local author's reference articles and held-out editing pair."""
from __future__ import annotations

import hashlib
from pathlib import Path
import unicodedata


def describe_text(name: str, body: str) -> dict:
    text = unicodedata.normalize("NFC", "".join(body.split()))
    if not text:
        raise ValueError(f"{name} 缺少正文")
    return {
        "file": name,
        "characters": len(text),
        "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def _describe(path: Path) -> dict:
    try:
        body = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path.name} 需要提供 UTF-8 正文文本") from exc
    # Copies of the same article can have different wrapping, BOM, or line endings.
    return describe_text(path.name, body)


def check_writing_samples(samples: list[Path], draft: Path, final: Path) -> dict:
    if not 3 <= len(samples) <= 5:
        raise ValueError("请选择 3～5 篇代表作")
    references = [_describe(path) for path in samples]
    seen = {item["content_sha256"] for item in references}
    if len(seen) != len(references):
        raise ValueError("代表作中有重复正文")
    original, edited = _describe(draft), _describe(final)
    if original["characters"] <= 1000:
        raise ValueError("对照初稿正文应超过 1,000 个非空白字符")
    if original["content_sha256"] in seen or edited["content_sha256"] in seen:
        raise ValueError("对照初稿和人工定稿均需独立于代表作")
    return {"references": references, "holdout": {"draft": original, "human_final": edited}}
