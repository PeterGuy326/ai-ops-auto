"""Verified draft operations using the existing Easel administrator session."""

import argparse
from dataclasses import dataclass
from html import unescape
import json
import re
from pathlib import Path
import sys
from time import sleep, time
from urllib.parse import unquote, urlencode, urlsplit

from ..content.article_images import verify_image_bytes
from .easel_wechat import easel_script_path
from .wechat_evidence import BodyImages, cdn_image, compact, compare_body, receipt_id, square_cover


@dataclass(frozen=True)
class Draft:
    title: str
    digest: str
    html: str
    cover: bytes
    images: dict[str, tuple[bytes, str]]


def prepare(title, digest, html_path, cover_path, count):
    if not title.strip() or len(title) > 64 or len(digest) > 120:
        raise ValueError("请检查标题（1–64 字）和摘要（不超过 120 字）")
    html = html_path.read_text(encoding="utf-8")
    parsed = BodyImages(html)
    if not html.strip() or parsed.wiki_image or parsed.unsupported:
        raise ValueError("正文为空或含未入库配图、嵌入内容或不可提交的链接")
    if not 0 <= count <= 20 or len(parsed.tags) != count:
        raise ValueError("正文配图数量与校验数不符（最多 20 张）")
    images = {}
    for i, (_, _, attrs) in enumerate(parsed.tags, 1):
        src = attrs.get("src", "")
        if src in images:
            continue
        try:
            relative = Path(unquote(src))
            parts = urlsplit(src)
            if (not src or parts.scheme or parts.netloc or parts.query
                    or parts.fragment or "\\" in src or relative.is_absolute() or ".." in relative.parts
                    or set(attrs).intersection({"data-src", "srcset", "data-srcset"})):
                raise ValueError()
            base = html_path.parent.resolve()
            source = (base / relative).resolve(strict=True)
            if not source.is_relative_to(base) or not source.is_file() or source.stat().st_size > 8 * 1024 * 1024:
                raise ValueError()
            data = source.read_bytes()
            images[src] = (data, verify_image_bytes(data))
        except (OSError, ValueError):
            raise ValueError(f"第 {i} 张配图缺失或无效，请使用包内 PNG 或 JPEG") from None
    if sum(len(data) for data, _ in images.values()) > 16 * 1024 * 1024:
        raise ValueError("正文配图总大小超过 16 MiB")
    cover = square_cover(cover_path)
    return Draft(title, digest, html, cover, images)


def _response(response):
    if not response.ok:
        return {}
    data = response.json()
    return data if isinstance(data, dict) else {}


def _ret(data):
    base = data.get("base_resp")
    code = data.get("ret", base.get("ret") if isinstance(base, dict) else None)
    return int(code) if re.fullmatch(r"-?[0-9]{1,10}", str(code)) else None


def _material(page, token, editor, name, data, mime):
    query = urlencode(dict(action="upload_material", f="json", scene=8, writetype="doublewrite",
                           groupid=1, ticket_id=editor["user_name"], ticket=editor["ticket"],
                           svr_time=int(time() * 1000), token=token, lang="zh_CN"))
    # A retry may leave an extra material. Draft creation has a separate single-attempt boundary.
    for attempt in range(3):
        try:
            reply = _response(page.request.post(
                "https://mp.weixin.qq.com/cgi-bin/filetransfer?" + query,
                multipart={"file": {"name": name, "mimeType": mime, "buffer": data}},
                headers={"Referer": page.url}, timeout=12000,
            ))
            content = reply.get("content")
            fields = content if isinstance(content, dict) else {}
            url = cdn_image(reply.get("cdn_url") or fields.get("cdn_url"))
            media = receipt_id(reply.get("media_id") or fields.get("media_id") or content)
            if _ret(reply) == 0 and url and (media or name != "cover.jpg"):
                return media, url
        except Exception:
            pass
        if attempt < 2:
            sleep(0.3 * (attempt + 1))
    return None, None


def read_editor(page, token, draft_id):
    """Read the exact editor document. A stale page or another draft fails closed."""
    query = urlencode(dict(t="media/appmsg_edit", action="edit", type=77, isMul=1,
                           appmsgid=draft_id, token=token, lang="zh_CN"))
    page.goto("https://mp.weixin.qq.com/cgi-bin/appmsg?" + query,
              wait_until="domcontentloaded", timeout=20000)
    page.wait_for_function("(id) => String(window.wx?.cgiData?.app_id) === id && "
                           "window.wx?.cgiData?.multi_appmsg_data?.length === 1",
                           arg=draft_id, timeout=10000)
    # Use the original server-side values instead of a list preview or a local HTML echo.
    return page.evaluate("""() => {
        const row = wx.cgiData.multi_appmsg_data[0];
        const body = row.content;
        return {title: row.title, digest: row.digest, html: body,
                cover: row.cdn_1_1_url || row.cdn_url};
    }""")


def create_verified(page, token, editor, draft, readback=read_editor):
    """Preflight is complete. Upload serially, create once, and verify the saved draft."""
    parsed = BodyImages(draft.html)
    evidence = {"images_expected": len(parsed.tags), "images_uploaded": 0, "assets_expected": len(draft.images)}
    cover_id, cover_url = _material(page, token, editor, "cover.jpg", draft.cover, "image/jpeg")
    if not cover_url:
        return {"stage": "cover_upload_failed", **evidence}
    urls = {}
    for index, (src, (data, suffix)) in enumerate(draft.images.items(), 1):
        _, url = _material(page, token, editor, f"body-{index:02d}{suffix}", data,
                           "image/png" if suffix == ".png" else "image/jpeg")
        if not url:
            return {"stage": "inline_upload_failed", "failed_asset": index, **evidence}
        urls[src] = url
        evidence["images_uploaded"] = len(urls)
    html = parsed.with_uploaded_images(urls)
    outgoing = BodyImages(html)
    if (outgoing.unsupported or len(outgoing.tags) != evidence["images_expected"]
            or any(not cdn_image(attrs.get("src")) for _, _, attrs in outgoing.tags)):
        return {"stage": "invalid_delivery_html", **evidence}

    query = urlencode(dict(t="ajax-response", sub="create", type=10, token=token, lang="zh_CN", f="json", ajax=1))
    form = dict(token=token, lang="zh_CN", f="json", ajax="1", random=str(time())[-6:], AppMsgId="",
                count="1", data_seq="0", operate_from="Chrome", isnew="1", articlenum="1",
                title0=draft.title, author0="", digest0=draft.digest, content0=html, sourceurl0="",
                show_cover_pic0="0", thumb_media_id0=cover_id, shortvideofileid0="", copyright_type0="0",
                fileid0="", need_open_comment0="0", only_fans_can_comment0="0", can_reward0="0",
                cdn_url0=cover_url, cdn_235_1_url0=cover_url, cdn_1_1_url0=cover_url, cdn_16_9_url0=cover_url)
    try:
        data = _response(page.request.post(
            "https://mp.weixin.qq.com/cgi-bin/operate_appmsg?" + query, form=form,
            headers={"Referer": page.url, "X-Requested-With": "XMLHttpRequest"}, timeout=25000,
        ))
    except Exception:
        data = {}
    code = _ret(data)
    if code not in (0, None):
        return {"stage": "draft_rejected", "platform_code": code, **evidence}
    draft_id = receipt_id(data.get("appMsgId") or data.get("appmsgid") or data.get("app_id"))
    if code != 0 or not draft_id or not draft_id.isdigit():
        return {"stage": "draft_save_unknown", **evidence}

    receipt = {"stage": "draft_readback_failed", "media_id": draft_id, **evidence}
    try:
        saved = readback(page, token, draft_id)
        if not isinstance(saved, dict) or not isinstance(saved.get("html"), str):
            return receipt
        actual = saved["html"]
        # Older editor responses return an HTML-escaped rich text string.
        if actual.lstrip().startswith("&lt;"):
            actual = unescape(actual)
        receipt.update(compare_body(html, actual))
        receipt["title_match"] = compact(draft.title) == compact(saved.get("title"))
        receipt["digest_match"] = not draft.digest or compact(draft.digest) == compact(saved.get("digest"))
        cover = cdn_image(saved.get("cover"))
        receipt["cover_match"] = bool(cover and urlsplit(cover).path == urlsplit(cover_url).path)
        if all(receipt[key] for key in ("body_match", "image_match", "title_match", "digest_match", "cover_match")):
            receipt["stage"] = "draft_verified"
    except Exception:
        pass
    return receipt


def run(args):
    from playwright.sync_api import sync_playwright

    draft = prepare(args.title, args.digest, args.html, args.cover, args.expected_images)
    sys.path.insert(0, str(easel_script_path().parent))
    import weixin_mp_stats as easel

    with sync_playwright() as playwright:
        ctx = easel._launch(playwright, args.headed, args.profile_base, None)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(easel.MP_HOME, wait_until="domcontentloaded", timeout=30000)
            token = easel._extract_token(page.url)
            if not token:
                return {"stage": "session_unavailable"}
            if not args.account or compact(easel._account_identity(page)["name"]) != compact(args.account):
                return {"stage": "account_mismatch"}
            editor = easel._editor_ctx(page, token)
            if not editor.get("ticket") or not editor.get("user_name"):
                return {"stage": "session_unavailable"}
            return create_verified(page, token, editor, draft)
        finally:
            ctx.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--cover", type=Path, required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--digest", default="")
    parser.add_argument("--expected-images", type=int, required=True)
    parser.add_argument("--profile-base")
    parser.add_argument("--account", required=True)
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args)
    except (ValueError, OSError):
        result = {"stage": "preflight_failed"}
    except Exception:
        result = {"stage": "draft_save_unknown"}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["stage"] == "draft_verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
