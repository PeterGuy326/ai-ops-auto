"""Render a local draft (markdown body + attached images) as WeChat MP inline-style HTML.

Matches the layout Codex used for this account (16px / 1.9 line-height / #3f3f3f, section+p,
images inlined as base64, a grey source line under each image). Output is a complete file that
``weixin_mp_stats.py publish --html`` accepts. Never publishes anything by itself.
"""

from __future__ import annotations

import base64
import re
from pathlib import Path

import markdown

P = "margin:0 0 18px;font-size:16px;line-height:1.9;letter-spacing:0.5px;color:#3f3f3f;text-align:justify;word-break:break-word;"
H2 = "margin:34px 0 14px;font-size:19px;font-weight:600;line-height:1.6;color:#1a1a1a;"
H3 = "margin:24px 0 10px;font-size:17px;font-weight:600;line-height:1.6;color:#1a1a1a;"
CAP = "margin:6px 0 22px;font-size:13px;line-height:1.6;color:#8a8a8a;text-align:center;"
IMG = "display:block;width:100%;height:auto;margin:14px 0 0;"
CODE = "margin:0 0 18px;padding:14px 16px;background:#f5f5f5;border-radius:6px;font-size:14px;line-height:1.7;color:#333;white-space:pre-wrap;word-break:break-all;font-family:Menlo,Consolas,monospace;"
QUOTE = "margin:0 0 18px;padding:10px 16px;border-left:3px solid #1f8a5b;background:#f7f7f7;color:#555;"


def _absolutize_images(html: str) -> str:
    """Make every <img src> an absolute local path so Easel's resolver finds and uploads it."""
    def repl(m: re.Match) -> str:
        before, src, after = m.group(1), m.group(2), m.group(3)
        path = Path(src).resolve()
        if not path.is_file():
            return f'<p style="{P}color:#c00;">[图片缺失：{path.name}]</p>'
        return f'{before}src="{path}"{after}'
    return re.sub(r'(<img[^>]*?)src="([^"]+)"([^>]*>)', repl, html)


def _inline_images(html: str, asset_dir: Path) -> str:
    """Replace each <img src="local path"> with a base64 data URI (WeChat's editor accepts inline data)."""
    def repl(m: re.Match) -> str:
        before, src, after = m.group(1), m.group(2), m.group(3)
        path = Path(src)
        if not path.is_file():
            return f'<p style="{P}color:#c00;">[图片缺失：{path.name}]</p>'
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        data = base64.b64encode(path.read_bytes()).decode()
        return f'{before}src="data:{mime};base64,{data}"{after}'
    return re.sub(r'(<img[^>]*?)src="([^"]+)"([^>]*>)', repl, html)


def render(body_md: str, images: dict[str, Path]) -> tuple[str, str]:
    """images: asset URL -> local file. Returns (html_body, plain_digest)."""
    # swap local API image URLs for file paths so the markdown renderer keeps <img> tags
    for url, path in images.items():
        body_md = body_md.replace(f"]({url})", f"]({path})")
    html = markdown.markdown(body_md, extensions=["fenced_code", "tables", "nl2br"])
    html = html.replace("<strong>", '<strong style="font-weight:600;color:#1a1a1a;">')
    html = html.replace("<code>", '<code style="padding:2px 6px;background:#f0f0f0;border-radius:4px;font-size:14px;font-family:Menlo,Consolas,monospace;color:#c7254e;">')
    html = re.sub(r"<h2>", f'<h2 style="{H2}">', html)
    html = re.sub(r"<h3>", f'<h3 style="{H3}">', html)
    html = html.replace("<p>", f'<p style="{P}">')
    html = html.replace("<pre><code", f'<pre style="{CODE}"><code').replace("<pre>", f'<pre style="{CODE}">')
    html = html.replace("<blockquote>", f'<blockquote style="{QUOTE}">')
    html = html.replace("<img ", f'<img style="{IMG}" ')
    # nl2br keeps an image and its italic source line inside one <p>: split the caption out, centre it in grey
    html = re.sub(
        r'(<img[^>]*?/>)<br ?/?>\s*<em>([^<]+)</em>(?:</p>)?',
        lambda m: m.group(1) + f'</p>\n<p style="{CAP}">{m.group(2)}</p>',
        html,
    )
    # a standalone italic line is a caption too
    html = re.sub(rf'<p style="{P}"><em>([^<]+)</em></p>', rf'<p style="{CAP}">\1</p>', html)
    html = re.sub(rf'<p style="{P}"></p>', "", html)
    # strip literal image-placeholders that never got a real image
    html = re.sub(r'<p style="[^"]+">\[图片[^\]]*\](<br ?/?>[^<]*)?</p>', "", html)
    # (captions are italic <em> lines and are kept; only a bare, non-italic 来源 line is a leftover placeholder)
    wrapped = f'<section style="font-size:16px;line-height:1.9;letter-spacing:0.5px;color:#3f3f3f;word-break:break-word;">{html}</section>'
    plain = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", body_md)
    plain = re.sub(r"[*#>`\[\]()]|^\|.*$", "", plain, flags=re.M)
    digest = re.sub(r"\s+", " ", plain).strip()[:120]
    return wrapped, digest


def render_article(article_id: int, out: Path) -> tuple[Path, str, str, list[Path]]:
    """Pull a draft from the local library and write its WeChat HTML. Returns (html, title, digest, covers)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from ai_ops.core.models import Article

    engine = create_engine("sqlite:///data/ai_ops.db")
    with Session(engine) as s:
        a = s.get(Article, article_id)
        body, title = a.body, a.title
        images = {}
        for asset in a.assets:
            if asset.asset_type == "image":
                images[f"http://127.0.0.1:8000/admin/api/articles/{article_id}/assets/{asset.id}"] = Path(asset.local_path)
        covers = [p for p in images.values() if p.name.lower().startswith("cover")]
    html, digest = render(body, images)
    # Easel's publish uploads local image files itself (filetransfer → mmbiz). Leave src as an
    # absolute local path; base64 data URIs are NOT accepted by the MP editor and render broken.
    html = _absolutize_images(html)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out, title, digest, covers
