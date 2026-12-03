"""Prepare an offline WeChat package from reviewed Markdown and its source images."""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

import markdown

from ai_ops.content.article_file import manuscript_text
from ai_ops.content.markdown_images import local_image_paths, rewrite_local_images
from ai_ops.publishers.easel_draft import prepare
from ai_ops.publishers.wechat_evidence import BodyImages, square_cover

P = "margin:0 0 18px;font-size:16px;line-height:1.9;letter-spacing:0.5px;color:#3f3f3f;text-align:justify;word-break:break-word;"
H2 = "margin:34px 0 14px;font-size:19px;font-weight:600;line-height:1.6;color:#1a1a1a;"
H3 = "margin:24px 0 10px;font-size:17px;font-weight:600;line-height:1.6;color:#1a1a1a;"
CAP = "margin:6px 0 22px;font-size:13px;line-height:1.6;color:#8a8a8a;text-align:center;"
IMG = "display:block;width:100%;height:auto;margin:14px 0 0;"
CODE = "margin:0 0 18px;padding:14px 16px;background:#f5f5f5;border-radius:6px;font-size:14px;line-height:1.7;color:#333;white-space:pre-wrap;word-break:break-all;font-family:Menlo,Consolas,monospace;"
QUOTE = "margin:0 0 18px;padding:10px 16px;border-left:3px solid #1f8a5b;background:#f7f7f7;color:#555;"



def render(body_md: str, images: dict[str, Path]) -> tuple[str, str]:
    if images:
        body_md = rewrite_local_images(body_md, {ref: path.as_posix() for ref, path in images.items()})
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
    # (captions are italic <em> lines and are kept; only a bare, non-italic 来源 line is a leftover placeholder)
    wrapped = f'<section style="font-size:16px;line-height:1.9;letter-spacing:0.5px;color:#3f3f3f;word-break:break-word;">{html}</section>'
    plain = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", body_md)
    plain = re.sub(r"[*#>`\[\]()]|^\|.*$", "", plain, flags=re.M)
    digest = re.sub(r"\s+", " ", plain).strip()[:120]
    return wrapped, digest



def package(source: Path, cover: Path, out: Path, captions: dict[str, str] | None = None, *, fit_cover=False):
    title, body = manuscript_text(source.name, source.read_text(encoding="utf-8-sig"), None)
    # Accept the local proof's editor metadata immediately below the title.
    author = re.match(r"^作者[：:].*\n", body)
    if author:
        body = body[author.end():]
    note = re.match(r"^摘要[：:]([^\n]+)\n", body)
    digest = note[1].strip() if note else ""
    if note:
        body = body[note.end():].lstrip()
    originals = local_image_paths(body)
    if len(originals) > 20 or set(captions or {}).difference(originals):
        raise ValueError("图片超过 20 张或来源表包含正文中不存在的图片")
    if re.search(r"^\s*\[图片[^\]]*\]", body, re.M):
        raise ValueError("正文仍有图片占位符")
    base = source.parent.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise ValueError("输出目录已存在")
    with tempfile.TemporaryDirectory(prefix=".wechat-prep-", dir=out.parent) as temp:
        root = Path(temp) / "package"
        root.mkdir()
        files = {}
        for i, ref in enumerate(originals, 1):
            original = (base / ref).resolve(strict=True)
            if (not original.is_relative_to(base) or not original.is_file()
                    or original.stat().st_size > 8 * 1024 * 1024):
                raise ValueError("配图必须是稿件目录中的文件")
            name = Path(f"image-{i:02d}{original.suffix.lower()}")
            shutil.copyfile(original, root / name)
            files[ref] = name
        html, fallback = render(body, files)
        parsed = BodyImages(html)
        refs = {path.as_posix(): ref for ref, path in files.items()}
        changes = []
        for _, end, attrs in parsed.tags:
            tail = html[end:]
            # Each reviewed caption can be carried from Markdown or supplied in the source map.
            caption = re.match(rf'\s*</p>\s*<p style="{re.escape(CAP)}">(.+?)</p>', tail, re.S)
            if caption:
                continue
            label = (captions or {}).get(refs.get(attrs.get("src")), "")
            closure = re.match(r"\s*</p>", tail)
            if not isinstance(label, str) or not label.strip() or not closure:
                raise ValueError("每张正文配图下方需有一行来源，或在 --captions 中提供来源")
            from html import escape

            offset = end + closure.end()
            changes.append((offset, f'<p style="{CAP}">{escape(label.strip())}</p>'))
        for offset, caption in reversed(changes):
            html = html[:offset] + caption + html[offset:]
        html_path = root / "draft.html"
        html_path.write_text(html, encoding="utf-8")
        cover_dest = root / ("cover" + cover.suffix.lower())
        if fit_cover:
            cover_dest = root / "cover.jpg"
            cover_dest.write_bytes(square_cover(cover, fit=True))
        else:
            shutil.copyfile(cover, cover_dest)
        count = len(parsed.tags)
        digest = digest or fallback
        prepared = prepare(title, digest, html_path, cover_dest, count)
        metadata = {"title": title, "digest": digest, "images_expected": count,
                    "assets_expected": len(prepared.images), "cover": cover_dest.name}
        (root / "draft.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        root.rename(out)
    return metadata


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--cover", type=Path, required=True)
    parser.add_argument("--captions", type=Path, help="JSON object mapping relative image paths to source captions")
    parser.add_argument("--fit-cover", action="store_true", help="fit artwork inside a 900×900 cover")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        captions = json.loads(args.captions.read_text(encoding="utf-8")) if args.captions else {}
        if not isinstance(captions, dict):
            raise ValueError("来源表必须是 JSON 对象")
        meta = package(args.source, args.cover, args.out, captions, fit_cover=args.fit_cover)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps({key: meta[key] for key in ("images_expected", "assets_expected")}, ensure_ascii=False))
