"""Bounded snapshots of public HTML pages explicitly shared with the assistant."""

import asyncio
import codecs
import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from ..config import settings
from .structure import opening_style


class SnapshotUnavailable(Exception):
    """A short reason which can safely be stored with the original link."""


class Body:
    def __init__(self):
        self.blocks = []
        self.words = []
        self.kind = "paragraph"
        self.images = []

    def flush(self):
        if self.words:
            self.blocks.append((self.kind, " ".join(self.words)))
            self.words.clear()
        self.kind = "paragraph"

    def start(self, tag, attrs):
        if tag in {"p", "div", "section", "li", "blockquote", "br", "figure", "figcaption", "pre"}:
            self.flush()
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.flush()
            self.kind = tag
        if tag == "img" and len(self.images) < 50:
            src = attrs.get("data-src") or attrs.get("src")
            if src:
                self.images.append((src, sum(kind == "paragraph" for kind, _ in self.blocks)
                                    + int(self.kind == "paragraph" and bool(self.words))))


_HIDDEN = {"script", "style", "noscript", "template", "nav", "footer", "aside", "svg"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
         "meta", "param", "source", "track", "wbr"}
_BODY_TAGS = {"p", "div", "section", "li", "blockquote", "figure", "figcaption", "pre",
              "h1", "h2", "h3", "h4", "h5", "h6"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.title = []
        self.fallback = Body()
        self.main = Body()
        self.in_title = False
        self.hidden = None
        self.stack = []
        self.main_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.hidden:
            return
        if tag in _HIDDEN:
            self.hidden = tag
            return
        if tag not in _VOID:
            self.stack.append(tag)
            if not self.main_depth and (tag in {"main", "article"} or attrs.get("id") == "js_content"):
                self.main_depth = len(self.stack)
                self.main.flush()
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            key = attrs.get("property") or attrs.get("name")
            if key and attrs.get("content"):
                self.meta.setdefault(key.lower(), attrs["content"])
        self.fallback.start(tag, attrs)
        if self.main_depth:
            self.main.start(tag, attrs)

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden:
                self.hidden = None
            return
        if tag == "title":
            self.in_title = False
        if tag in _BODY_TAGS:
            self.fallback.flush()
            if self.main_depth:
                self.main.flush()
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        elif tag in self.stack:
            index = len(self.stack) - 1 - self.stack[::-1].index(tag)
            del self.stack[index:]
        if self.main_depth > len(self.stack):
            self.main.flush()
            self.main_depth = 0

    def handle_data(self, data):
        if not self.hidden and data.strip():
            if self.in_title:
                self.title.append(data.strip())
            else:
                self.fallback.words.append(data.strip())
                if self.main_depth:
                    self.main.words.append(data.strip())

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)


def image_url(base, value):
    if value:
        url = urljoin(base, value)
        try:
            parsed = urlsplit(url)
        except ValueError:
            return None
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username:
            return url[:4096] if len(url) <= 4096 else None


def public_address(value: str) -> bool:
    ip = ipaddress.ip_address(value)
    if ip.version == 6 and (
        ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96")
    ):
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


async def read_page(original: str):
    url = httpx.URL(original)
    for _ in range(6):
        if url.host == "mp.weixin.qq.com" and url.path.rstrip("/") == "/mp/wappoc_appmsgcaptcha":
            raise SnapshotUnavailable("微信要求本人验证，已保留原链接")
        if (
            url.scheme not in {"https", "http"}
            or not url.host
            or url.userinfo
            or url.port not in {None, 80, 443}
            or "%" in url.host
        ):
            raise SnapshotUnavailable("仅支持公网 HTTP(S) 网页")
        port = url.port or (443 if url.scheme == "https" else 80)
        addresses = await asyncio.get_running_loop().getaddrinfo(
            url.raw_host.decode("ascii"),
            port,
            type=socket.SOCK_STREAM,
        )
        ips = [address[4][0] for address in addresses]
        if (
            settings.im_snapshot_alidns_fallback
            and ips
            and all(ipaddress.ip_address(ip) in ipaddress.ip_network("198.18.0.0/15") for ip in ips)
        ):
            # Some local network clients synthesize an address for every hostname.
            # Resolve just the hostname and still pin and verify the public address below.
            async with httpx.AsyncClient(trust_env=False, timeout=4) as dns:
                answer = await dns.get(
                    "https://dns.alidns.com/resolve",
                    params={"name": url.raw_host.decode("ascii"), "type": "A"},
                )
                answer.raise_for_status()
                ips = [
                    rr["data"]
                    for rr in answer.json().get("Answer", [])
                    if rr.get("type") == 1 and isinstance(rr.get("data"), str)
                ]
        if not ips or not all(public_address(ip) for ip in ips):
            raise SnapshotUnavailable("目标不是公网网页")
        # Pin this hop's validated address, keeping the origin for Host and TLS verification.
        headers = {"Host": url.netloc.decode("ascii"), "Accept-Encoding": "identity"}
        async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
            async with client.stream(
                "GET",
                url.copy_with(host=ips[0]),
                headers=headers,
                extensions={"sni_hostname": url.raw_host.decode("ascii")},
            ) as response:
                if response.has_redirect_location:
                    url = url.join(response.headers["location"])
                    continue
                if not response.is_success:
                    raise SnapshotUnavailable(f"HTTP {response.status_code}")
                media_type = (
                    response.headers.get("content-type", "").partition(";")[0].lower().strip()
                )
                if (
                    media_type not in {"text/html", "application/xhtml+xml"}
                    or response.headers.get("content-encoding", "identity").lower() != "identity"
                ):
                    raise SnapshotUnavailable("网页格式不支持")
                data = bytearray()
                async for chunk in response.aiter_raw():
                    if len(data) + len(chunk) > 2_000_000:
                        raise SnapshotUnavailable("网页超过 2 MB")
                    data.extend(chunk)
                encoding = response.charset_encoding or "utf-8"
                try:
                    codecs.lookup(encoding)
                    html = data.decode(encoding, errors="replace")
                except LookupError:
                    html = data.decode("utf-8", errors="replace")
                return str(url), html
    raise SnapshotUnavailable("跳转次数过多")


def fetch(url: str) -> dict:
    async def bounded():
        async with asyncio.timeout(15):
            return await read_page(url)

    try:
        final_url, html = asyncio.run(bounded())
        page = Page()
        try:
            page.feed(html)
            page.close()
        except AssertionError as exc:
            raise SnapshotUnavailable("网页 HTML 无法解析") from exc
        page.main.flush()
        page.fallback.flush()
        content = page.main if page.main.blocks else page.fallback
        placements = [
            {"url": absolute, "after_paragraph": position}
            for src, position in content.images if (absolute := image_url(final_url, src))
        ]
        cover = image_url(final_url, page.meta.get("og:image"))
        images = list(dict.fromkeys(
            [url for url in [cover, *(item["url"] for item in placements)] if url]
        ))
    except (
        OSError,
        TimeoutError,
        UnicodeError,
        httpx.HTTPError,
        httpx.InvalidURL,
        ValueError,
    ) as exc:
        raise SnapshotUnavailable("网页连接或解析失败") from exc
    title = page.meta.get("og:title") or " ".join(page.title)
    body = "\n\n".join(text for _, text in content.blocks) or page.meta.get("description", "")
    opening = next((text[:280] for kind, text in content.blocks if kind == "paragraph"), "")
    if not title and not body:
        raise SnapshotUnavailable("没有可读内容")
    return {
        "final_url": final_url,
        "title": title[:512],
        "author": (page.meta.get("author") or page.meta.get("article:author") or "")[:512] or None,
        "text": body[:65536],
        "images": images,
        "cover": cover or (images[0] if images else None),
        "published_at": (page.meta.get("article:published_time") or "")[:128] or None,
        "structure": {
            "headings": [
                {"level": int(kind[1]), "text": text[:160]}
                for kind, text in content.blocks if kind != "paragraph"
            ][:30],
            "paragraph_lengths": [len(text) for kind, text in content.blocks if kind == "paragraph"][:1000],
            "opening": opening,
            "opening_style": opening_style(opening),
            "image_positions": [item["after_paragraph"] for item in placements],
        },
    }
