"""公众号草稿逐字读回 — 把 Phase 1 实测摸通的读回通道固化为可复用模块。

读回通道（2026-11-18 实测，evidence-card-001）：
  * 草稿箱服务端内嵌 ``window.wx.cgiData`` → 标题/摘要（逐字）。
  * 编辑器使用当前会话重新取得的 token，载入后校验服务端返回的草稿 ID 和文章数。
  * 预览临时链接触发微信环境验证页，**不可**做读回通道；GET 接口被 CSRF 拦。

比对纪律：剔除源文件 META 编辑备注（HTML 注释）；代码围栏内不做 markdown 剥离
（否则 ``# 注释`` 被误当标题剥掉）。本模块的纯比对逻辑可离线单测；浏览器提取
fail-closed，任何异常返回 None，绝不伪造读回结果。
"""
from __future__ import annotations

import re
from pathlib import Path

_META_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE_RE = re.compile(r"^(```|~~~)")


def strip_meta_comments(md: str) -> str:
    return _META_COMMENT_RE.sub("", md)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", text)


def split_paragraphs(md: str) -> list[str]:
    """按空行分段；代码围栏整体作为一段，围栏内不剥离 markdown 符号。"""
    md = strip_meta_comments(md)
    paras: list[str] = []
    buf: list[str] = []
    in_fence = False
    for line in md.splitlines():
        if _FENCE_RE.match(line.strip()):
            in_fence = not in_fence
            if not in_fence:
                paras.append("\n".join(buf))
                buf = []
            continue
        if in_fence:
            buf.append(line)
            continue
        if not line.strip():
            if buf:
                paras.append("\n".join(buf))
                buf = []
            continue
        # 围栏外剥离行首 markdown 标记（标题/列表/引用），保留正文文字。
        line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
        line = line.replace("**", "")
        line = line.replace("`", "")
        # 表格分隔行（|---|---|）不渲染，整行剔除；其余表格行去竖线取单元格文字。
        if re.fullmatch(r"\s*\|?[\s:|-]*-[\s:|-]*\|?\s*", line):
            continue
        line = line.replace("|", "")
        buf.append(re.sub(r"^\s*(#{1,6}\s+|[-*+]\s+|>\s?|\d+\.\s+)", "", line))
    if buf:
        paras.append("\n".join(buf))
    return [p for p in (_normalize(x) for x in paras) if p]


def compare_article(
    source_md: str,
    readback_title: str,
    readback_digest: str,
    readback_body: str,
    source_title: str | None = None,
    source_digest: str | None = None,
) -> dict:
    """逐字比对标题/摘要/正文段落，返回可复核的匹配报告（不伪造）。"""
    src_paras = split_paragraphs(source_md)
    rb_norm = _normalize(readback_body)
    mismatches = []
    matched = 0
    for i, para in enumerate(src_paras):
        if para and para in rb_norm:
            matched += 1
        else:
            mismatches.append({"index": i, "source": para[:80]})
    title_match = source_title is None or _normalize(source_title) == _normalize(readback_title)
    digest_match = source_digest is None or _normalize(source_digest) == _normalize(readback_digest)
    return {
        "title_match": bool(title_match),
        "digest_match": bool(digest_match),
        "body_matched": matched,
        "body_total": len(src_paras),
        "body_all_match": matched == len(src_paras),
        "mismatches": mismatches,
    }


async def readback_draft(profile_dir: str, draft_id: str) -> dict | None:
    """Read one saved draft from its explicitly selected Easel profile."""
    import asyncio

    return await asyncio.to_thread(_readback_sync, Path(profile_dir), draft_id)


def _readback_sync(profile: Path, draft_id: str) -> dict | None:
    import sys

    from playwright.sync_api import sync_playwright

    from .easel_draft import read_editor
    from .easel_wechat import easel_script_path
    from .wechat_evidence import BodyImages, VisibleText

    if not draft_id.isascii() or not draft_id.isdigit() or not profile.is_dir():
        return None
    sys.path.insert(0, str(easel_script_path().parent))
    import weixin_mp_stats as easel

    if profile.name != easel.PROFILE_NAME:
        return None
    try:
        with sync_playwright() as p:
            ctx = easel._launch(p, False, str(profile.parent), None)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(easel.MP_HOME, wait_until="domcontentloaded", timeout=30000)
                token = easel._extract_token(page.url)
                if not token:
                    return None
                saved = read_editor(page, token, draft_id)
                if not isinstance(saved.get("html"), str):
                    return None
                return {"title": saved.get("title") or "", "digest": saved.get("digest") or "",
                        "body": " ".join(VisibleText(saved["html"]).parts), "draft_id": draft_id,
                        "image_count": len(BodyImages(saved["html"]).tags)}
            finally:
                ctx.close()
    except Exception:
        return None
