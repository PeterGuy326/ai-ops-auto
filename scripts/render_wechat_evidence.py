"""Render an existing CLI transcript, code file, or redacted chat export to SVG and PNG."""

import argparse
from html import escape
import json
from pathlib import Path
import subprocess
import unicodedata

from ai_ops.publishers.wechat_evidence import redact_credentials


SOURCES = {"cli": "本机命令实跑输出", "chat": "群聊记录（发送人已匿名）", "code": "代码文件"}


def evidence_text(path, kind, redact):
    if path.stat().st_size > 128 * 1024:
        raise ValueError("请选择 128 KiB 以内的原始证据片段")
    source = path.read_text(encoding="utf-8-sig")
    if kind == "chat":
        rows = json.loads(source)
        if not isinstance(rows, list) or not rows:
            raise ValueError("群聊记录须为包含 time、sender、text 的 JSON 数组")
        names = {}
        lines = []
        for row in rows:
            if not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in ("time", "sender", "text")):
                raise ValueError("群聊记录须包含 time、sender、text 字符串")
            name = row["sender"].strip()
            if not name:
                raise ValueError("群聊记录缺少发送人")
            label = names.setdefault(name, f"发言人 {len(names) + 1}")
            lines.append(f'{row["time"]}  {label}\n{row["text"]}')
        redact = [*redact, *names]
        source = "\n\n".join(lines)
    for item in sorted(set(redact), key=len, reverse=True):
        if item:
            source = source.replace(item, "[已脱敏]")
    source = redact_credentials(source).replace("\r", "").expandtabs(4)
    if not source.strip() or any(ord(char) < 32 and char != "\n" for char in source):
        raise ValueError("证据为空或含终端控制字符，请先导出纯文本")
    return source


def render_svg(text, kind, provenance):
    # Wrap without dropping characters. A full-width glyph takes two columns.
    lines = []
    for original in text.splitlines():
        width = 0
        current = []
        for char in original:
            cell = 2 if unicodedata.east_asian_width(char) in {"F", "W", "A"} else 1
            if width + cell > 88:
                lines.append("".join(current))
                current.clear()
                width = 0
            current.append(char)
            width += cell
        lines.append("".join(current))
    if len(lines) > 90 or len(provenance) > 48 or not provenance.strip() or "\n" in provenance:
        raise ValueError("请选择 90 行以内的证据片段，并使用不超过 48 字的来源")
    width = 1200
    height = 108 + len(lines) * 28
    footer = f"来源 · {SOURCES[kind]} · {provenance}"
    rows = [f'<text x="35" y="{52 + i * 28}" xml:space="preserve">{escape(line)}</text>'
            for i, line in enumerate(lines)]
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        '<rect width="100%" height="100%" fill="#16232b"/>'
        '<g fill="#f0f3f5" font-family="DejaVu Sans Mono, Noto Sans CJK SC, monospace" font-size="20">'
        + "".join(rows)
        + f'</g><text x="35" y="{height - 25}" fill="#b7c9d3" font-size="18" '
        f'font-family="Noto Sans CJK SC, sans-serif">{escape(footer)}</text></svg>'
    )
    return svg, width, height


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--kind", choices=tuple(SOURCES), required=True)
    parser.add_argument("--provenance", required=True)
    parser.add_argument("--redact-file", type=Path, help="one private term per line")
    parser.add_argument("--svg", type=Path, required=True)
    parser.add_argument("--png", type=Path)
    args = parser.parse_args()
    try:
        redact = args.redact_file.read_text(encoding="utf-8").splitlines() if args.redact_file else []
        text = evidence_text(args.source, args.kind, redact)
        svg, width, height = render_svg(text, args.kind, args.provenance)
        args.svg.write_text(svg, encoding="utf-8")
        if args.png:
            subprocess.run(["svg2png", str(args.svg), str(args.png), f"{width}x{height}"], check=True)
    except (ValueError, OSError, subprocess.SubprocessError):
        parser.exit(1, "无法渲染证据，请检查输入格式、长度和 svg2png 环境。\n")


if __name__ == "__main__":
    main()
