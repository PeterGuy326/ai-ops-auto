"""Shared validation for WeChat delivery and receipts."""

from html import escape
from html.parser import HTMLParser
import re
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit


def square_cover(path, *, fit=False):
    """Read a genuine 1:1 cover or fit the original artwork into a square delivery copy."""
    from io import BytesIO

    from PIL import Image, ImageOps

    from ..content.article_images import verify_image_bytes

    if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("封面需为完整可读的 PNG 或 JPEG，且大小在 8 MiB 以内")
    data = path.read_bytes()
    verify_image_bytes(data)
    with Image.open(BytesIO(data)) as original:
        rgba = ImageOps.exif_transpose(original).convert("RGBA")
        if rgba.width != rgba.height and not fit:
            raise ValueError("公众号封面必须为 1:1 方图")
        rgb = Image.new("RGB", rgba.size, "white")
        rgb.paste(rgba, mask=rgba.getchannel("A"))
        rgb = ImageOps.pad(rgb, (900, 900), color=rgb.getpixel((0, 0)), method=Image.Resampling.LANCZOS)
        output = BytesIO()
        rgb.save(output, "JPEG", quality=92)
        return output.getvalue()


class BodyImages(HTMLParser):
    """Collect real image tags and replace only their source in the delivery copy."""

    def __init__(self, html: str):
        super().__init__()
        self.html = html
        self.line_offsets = [0]
        self.line_offsets.extend(i + 1 for i, ch in enumerate(html) if ch == "\n")
        self.tags = []
        self.wiki_image = False
        self.unsupported = False
        self.in_code = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        if (tag in {"script", "iframe", "object", "embed", "picture", "source", "base", "link", "style", "video"}
                or len(attrs_dict) != len(attrs)
                or any(key.startswith("on") or (key == "style" and "url(" in (value or "").lower())
                       for key, value in attrs)):
            self.unsupported = True
        if tag == "a" and attrs_dict.get("href"):
            target = attrs_dict["href"]
            try:
                link = urlsplit(target)
                if (not target.startswith("#") and
                        (link.scheme not in {"http", "https"} or not link.hostname
                         or link.username or link.password or link.hostname in {"localhost", "127.0.0.1", "::1"}
                         or any(key.lower() in {"token", "access_token", "ticket", "secret", "appid", "session"}
                                for key in parse_qs(link.query)))):
                    self.unsupported = True
            except ValueError:
                self.unsupported = True
        if tag == "code":
            self.in_code = True
        if tag == "img":
            if {"srcset", "data-srcset", "data-src"}.intersection(attrs_dict):
                self.unsupported = True
            line, col = self.getpos()
            begin = self.line_offsets[line - 1] + col
            self.tags.append((begin, begin + len(self.get_starttag_text()), dict(attrs)))

    def handle_endtag(self, tag):
        if tag == "code":
            self.in_code = False

    def handle_data(self, data):
        if not self.in_code and "![[" in data:
            self.wiki_image = True

    def local_sources(self):
        sources = (attrs.get("src") or "" for _, _, attrs in self.tags)
        return list(dict.fromkeys(src for src in sources if not src.startswith(("https://", "http://"))))

    def with_uploaded_images(self, urls):
        pieces = []
        cursor = 0
        for start, end, attrs in self.tags:
            src = attrs.get("src")
            if src not in urls:
                continue
            attributes = {**attrs, "src": urls[src]}
            tag = " ".join(f'{key}="{escape(value or "", quote=True)}"' for key, value in attributes.items())
            pieces.extend((self.html[cursor:start], f"<img {tag} />"))
            cursor = end
        pieces.append(self.html[cursor:])
        return "".join(pieces)


def cdn_image(url):
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit("https:" + url if url.startswith("//") else url)
        if (parts.scheme in {"https", "http"} and parts.netloc == "mmbiz.qpic.cn"
                and parts.path.startswith("/") and len(parts.path) > 1 and not parts.fragment
                and not set(parse_qs(parts.query)).difference({"wx_fmt", "wxfrom", "wx_lazy", "wx_co", "tp"})
                and not re.search(r"[\s\\]", url)):
            return urlunsplit(("https", parts.netloc, parts.path, parts.query, ""))
    except ValueError:
        pass
    return None


def public_article_url(url):
    """Canonicalize public article links and discard all non-identity parameters."""
    if not isinstance(url, str) or re.search(r"[\s\\]", url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or parts.netloc != "mp.weixin.qq.com":
        return None
    if re.fullmatch(r"/s/[A-Za-z0-9_-]{1,128}", parts.path):
        return f"https://mp.weixin.qq.com{parts.path}"
    if parts.path != "/s":
        return None
    query = parse_qs(parts.query)
    identity = {}
    for key, pattern in (("__biz", r"[A-Za-z0-9_+=/-]{1,128}"), ("mid", r"[0-9]{1,20}"),
                         ("idx", r"[0-9]{1,6}"), ("sn", r"[A-Fa-f0-9]{32}")):
        values = query.get(key, [])
        if len(values) != 1 or not re.fullmatch(pattern, values[0]):
            return None
        identity[key] = values[0]
    return "https://mp.weixin.qq.com/s?" + urlencode(identity)


def receipt_id(value):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) else None


class VisibleText(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.parts = []
        self.feed(html)
        self.close()

    def handle_data(self, data):
        self.parts.append(data)


def compact(text):
    return re.sub(r"\s+", "", text or "")


def compare_body(expected, actual):
    """Compare normalized text and ordered CDN image identities across editor markup."""
    wanted = [cdn_image(attrs.get("src")) for _, _, attrs in BodyImages(expected).tags]
    seen = [cdn_image(attrs.get("data-src") or attrs.get("src"))
            for _, _, attrs in BodyImages(actual).tags]
    # The CDN query may change with WeChat's image format and resizing choices.
    def identities(urls):
        return [urlsplit(url).path if url else None for url in urls]

    text_match = compact("".join(VisibleText(expected).parts)) == compact("".join(VisibleText(actual).parts))
    image_match = None not in wanted and None not in seen and identities(wanted) == identities(seen)
    return {"images_expected": len(wanted), "images_read_back": len(seen),
            "image_match": image_match, "body_match": text_match}


def redact_credentials(text):
    """Redact named credential values in evidence copied from logs."""
    text = re.sub(r"(?im)^(\s*(?:authorization|cookie|set-cookie)\s*:).*$", r"\1 [已脱敏]", text)
    return re.sub(
        r"""(?ix)(\b(?:access_token|refresh_token|token|ticket|appsecret|app[_-]?id|secret|api[_-]?key|password)
                 ["']?\s*[:=]\s*["']?)[^\s"'&,}\]]+""",
        r"\1[已脱敏]", text,
    )
