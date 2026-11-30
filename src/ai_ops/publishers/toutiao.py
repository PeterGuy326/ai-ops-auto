"""今日头条 / 头条号 Publisher — 自建实现（开源缺口确认后的合理例外）。

gh search 多关键词穷尽（toutiao publish/api/skill 等），唯二命中：
  - axdlee/toutiao-publish（shell skill）
  - OceanBBBBbb/auto_write_toutiaohao（历史实现）
都不够成熟，所以自建。

走和 ZhihuPublisher 一致的"Playwright + patchright factory"路径，
复用 runtime/playwright_factory 反检测能力，不重复造轮子。

实测验证（2026 Q2）：
  - 登录 URL：https://mp.toutiao.com/auth/page/login
  - 发布入口：https://mp.toutiao.com/profile_v4/graphic/publish
  - 编辑器：ProseMirror（字节系通用），逐字 keyboard.type 会被风控 + 慢，
    实测改走 HTML markdown → ClipboardEvent paste 注入；
  - 封面：抽屉式（先点 + 卡片 → 抽屉 file input → 抽屉「确定」→ 主页面渲染）；
  - 发布：两步（「预览并发布」进预览页 → 预览页「确认发布」才真发服务端）。

凭证格式：与 ZhihuPublisher 相同 ({"cookies": [...]})，cookies 即 Playwright cookies list。

提交时只采用本次文章发布请求的成功响应 ID。按该 ID 回读作品卡片，补充作品链接和指标。
"""
from __future__ import annotations

import asyncio
import random
import re
from importlib.metadata import version
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree

from ..config import settings
from ..core.enums import AccountHealth, AssetType, ContentType, Platform, PublisherKind
from ..core.schemas import PublishContent, PublishResult
from ..runtime.playwright_factory import get_async_playwright, get_launch_kwargs
from ..runtime.receipts import write_publish_receipt
from .base import (AgentContractAssetRule, AgentContractRendererDescriptor,
                   AgentContractRendererUnavailable, PublisherBase)


# ---------------- URL ----------------
LOGIN_URL = "https://mp.toutiao.com/auth/page/login"
HOME_URL = "https://mp.toutiao.com/profile_v4/index"
PUBLISH_URL = "https://mp.toutiao.com/profile_v4/graphic/publish"

# ---------------- Selectors（实测验证，2026 Q2）----------------
# 头条发布页只有一个 textarea，就是标题
SEL_TITLE_INPUT = "textarea"
# 字节系通用富文本编辑器
SEL_BODY_EDITOR = ".ProseMirror"

# 封面上传是抽屉式：先点 + 卡片，弹出 byte-drawer
SEL_COVER_ADD_PLUS = ".article-cover-add"
SEL_COVER_DRAWER_FILE_INPUT = ".upload-image-panel input[type=file]"
SEL_COVER_DRAWER_CONFIRM = (
    '.byte-drawer-wrapper button.byte-btn-primary.byte-btn-size-large:has-text("确定")'
)
SEL_COVER_PREVIEW_IMG = ".article-cover-images img"

# 发布是两步：第一步进预览页，第二步在预览页才真发
SEL_PUBLISH_BTN = 'button:has-text("预览并发布")'
SEL_FINAL_CONFIRM_BTN = 'button:has-text("确认发布")'

# 发布完成后去作品管理后台抓 /item/{id}/ 真实链接 + 互动指标（Task C 闭环）
# 直接拿 page.url 只能拿到发布页 URL，不可分享、不可定位真文章，下游分析/分享全失效。
# 同时该页面 .article-card 上已显示 view/comment/like，一次 navigate 顺手都抓出来。
PROFILE_ARTICLES_URL = "https://mp.toutiao.com/profile_v4/graphic/articles"
SEL_ARTICLE_CARD = ".article-card"
# 作品管理后台按时间倒序排列，第一个 .article-card 即最新发布的那篇
SEL_ARTICLE_CARD_ITEM_LINK = '.article-card a[href*="/item/"]'

# 互动指标 selector —— 业界常见命名 + 兜底 [class*=] 模糊匹配
# TODO[tt-real]: 首次真发后 inspect DOM 回填真实 class 名（byte-design 系命名约定可能带 hash 后缀）
ARTICLE_CARD_VIEW_SELECTOR = ".article-card-data-view"
ARTICLE_CARD_COMMENT_SELECTOR = ".article-card-data-comment"
ARTICLE_CARD_LIKE_SELECTOR = ".article-card-data-like"


# ---------------- 数字解析（统一沉到 core/parsers，保留别名兼容旧调用方）----------------
# TD-Z3-debt 闭环（2026 Q2）：通用 UI 数字解析逻辑搬到 core/parsers.py 作为基础设施层，
# 让 scheduler 也能正向 import，解除 worker → toutiao 反向依赖。
# 这里保留 `_parse_count` 别名 → 模块内 4 处调用 + tests/test_toutiao_publisher.py
# 的 `from ai_ops.publishers.toutiao import _parse_count` 全部零改动继续工作。
from ..core.parsers import parse_count as _parse_count  # noqa: E402,F401


async def _random_delay(lo: float, hi: float) -> None:
    """随机停顿，模拟人工节奏，规避头条节奏检测。"""
    await asyncio.sleep(random.uniform(lo, hi))


# ---------------- DOM 抓取 JS（publish + collect 两条路径共用）----------------
# 抓单张卡片的全字段（url + 三个计数）。
# - 入参 match_post_id: None 表示取最新一张（publish 路径）；
#   非空表示从所有卡片里找 href 包含 match_post_id 的那张（collect 路径）
# - 抓不到字段返回原始文本字符串，由 Python 侧 _parse_count 统一兜底为 0
# - 多 selector 兜底：先精确类名，再 [class*=] 模糊，最后 text=阅读/评论/点赞 邻接节点
_EXTRACT_CARD_JS = r"""
(args) => {
    const matchId = args && args.matchPostId ? String(args.matchPostId) : null;
    const cards = Array.from(document.querySelectorAll('.article-card'));
    if (cards.length === 0) return null;

    let card = null;
    if (matchId) {
        for (const c of cards) {
            const a = c.querySelector('a[href*="/item/"]');
            if (a && new URL(a.href).pathname.replace(/\/$/, '') === '/item/' + matchId) {
                card = c;
                break;
            }
        }
        if (!card) return null;
    } else {
        card = cards[0];  // 无 ID 的页面探测只用于诊断。
    }

    const a = card.querySelector('a[href*="/item/"]');
    const url = a ? a.href : null;

    // 字段抓取：精确 selector -> 模糊 [class*=] -> 文本邻接 三层兜底
    const pickText = (selectors, keyword) => {
        for (const sel of selectors) {
            const el = card.querySelector(sel);
            if (el) {
                const t = (el.textContent || '').trim();
                if (t) return t;
            }
        }
        // text 邻接兜底：找含 keyword 的节点，取其父/兄弟里的数字
        if (keyword) {
            const all = card.querySelectorAll('*');
            for (const el of all) {
                const t = (el.textContent || '').trim();
                if (t && t.indexOf(keyword) >= 0 && t.length < 30) {
                    return t;  // 让 Python 侧 _parse_count 抽数字
                }
            }
        }
        return '';
    };

    return {
        url: url,
        view_count: pickText(['.article-card-data-view', '[class*="view"]', '[class*="read"]'], '阅读'),
        comment_count: pickText(['.article-card-data-comment', '[class*="comment"]'], '评论'),
        like_count: pickText(['.article-card-data-like', '[class*="like"]', '[class*="digg"]'], '点赞'),
        share_count: pickText(['.article-card-data-share', '[class*="share"]'], '转发'),
        publish_time: pickText(['.article-card-publish-time', '[class*="time"]', '[class*="date"]'], ''),
    };
}
"""


def _publish_request(request):
    url = urlsplit(request.url)
    return (request.method == "POST" and url.scheme == "https" and url.netloc == "mp.toutiao.com"
            and "/article/" in url.path and url.path.rstrip("/").rsplit("/", 1)[-1] in {
                "publish", "submit", "publish_article", "publish_article_post"})


def _receipt_id(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return None
    codes = [payload[k] for k in ("code", "err_no", "errno", "errcode") if k in payload]
    if payload.get("success") is False or any(type(c) is not int or c != 0 for c in codes):
        return None
    if not codes and payload.get("message") != "success" and payload.get("success") is not True:
        return None
    for field in ("article_id", "pgc_id", "id"):
        value = payload["data"].get(field)
        if type(value) in (str, int) and re.fullmatch(r"[1-9][0-9]{0,31}", str(value)):
            return str(value)
    return None


def _has_counts(metadata):
    return all(re.search(r"[0-9]", str(metadata.get(field, "")))
               for field in ("view_count", "comment_count", "like_count", "share_count"))


def _body_html(body):
    import markdown
    return markdown.markdown(body, extensions=["fenced_code", "tables", "nl2br"])


class ToutiaoPublisher(PublisherBase):
    platform = Platform.TOUTIAO
    kind = PublisherKind.SOCIAL_AUTO_UPLOAD  # 复用枚举
    supports_metrics = True

    def __init__(self):
        if settings.toutiao_exact_publish_enabled:
            self.agent_contract_renderer_descriptor = AgentContractRendererDescriptor(
                renderer_id="toutiao.browser.article", platform=self.platform, publisher_kind=self.kind,
                contract_version="1+markdown-" + version("markdown"), adapter_version="1",
                asset_rules=(AgentContractAssetRule(asset_type=AssetType.IMAGE, min_count=0, max_count=1),),
            )

    def render_agent_contract_payload(self, content):
        if (content.content_type not in (ContentType.IMAGE_TEXT, ContentType.LONG_ARTICLE)
                or not content.title.strip() or not content.body.strip() or content.videos or content.tags
                or content.extra or len(content.images) > 1):
            raise AgentContractRendererUnavailable("头条送审支持文章正文和最多一张封面")
        html = _body_html(content.body)
        allowed = {"p", "br", "hr", "strong", "em", "a", "img", "ul", "ol", "li", "blockquote",
                   "h1", "h2", "h3", "h4", "h5", "h6", "pre", "code", "table", "thead", "tbody",
                   "tr", "th", "td"}
        try:
            elements = ElementTree.fromstring("<article>" + html + "</article>")
        except ElementTree.ParseError:
            raise AgentContractRendererUnavailable("头条正文含无法核对的 HTML") from None
        for node in list(elements.iter())[1:]:
            attrs = {"a": {"href", "title"}, "img": {"src", "title", "alt"}, "code": {"class"}}.get(node.tag, set())
            if node.tag not in allowed or node.attrib.keys() - attrs:
                raise AgentContractRendererUnavailable("头条正文含不支持的标签或属性")
            for key in ("href", "src"):
                if key in node.attrib and urlsplit(node.attrib[key]).scheme not in {"https", "http"}:
                    raise AgentContractRendererUnavailable("正文链接或配图需要完整的 HTTP(S) 地址")
        return {"title": content.title, "body_html": html, "cover": bool(content.images)}

    def _journal(self, content, result):
        write_publish_receipt(job_id=content.job_id, operation_id=content.operation_id,
                              publisher_kind=self.kind.value, result=result)
        return result

    async def login(self, account_id: int, credential: dict) -> bool:
        """有窗口模式打开头条号登录页，等用户扫码完成后从 context 拿 cookies。

        实测：登录成功后 URL 会从 auth/login 跳走（通常到 profile_v4 或 index），
        以此判定比等待 avatar selector 更稳——头条 UI 经常微调，URL 判定语义最稳。
        """
        async_playwright = get_async_playwright()
        kwargs = get_launch_kwargs()
        kwargs["headless"] = False  # 登录必须有窗口

        async with async_playwright() as p:
            browser = await p.chromium.launch(**kwargs)
            try:
                ctx = await browser.new_context()
                page = await ctx.new_page()
                await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)

                # poll：等 URL 跳离 login/auth 即视为登录成功
                max_wait, waited = 300, 0
                while waited < max_wait:
                    await asyncio.sleep(2)
                    waited += 2
                    url = page.url or ""
                    if (
                        url
                        and "login" not in url
                        and "auth" not in url
                        and not url.startswith("about:blank")
                    ):
                        cookies = await ctx.cookies([
                            "https://mp.toutiao.com",
                            "https://www.toutiao.com",
                        ])
                        credential["cookies"] = cookies
                        return bool(cookies)
                return False
            finally:
                await browser.close()

    async def publish(
        self,
        account_id: int,
        credential: dict,
        content: PublishContent,
    ) -> PublishResult:
        if content.content_type == ContentType.VIDEO:
            return PublishResult(
                success=False,
                error="头条视频走 mp.toutiao.com/profile_v4/xigua/publish_video 路径，本 publisher 仅做图文/长文",
            )
        cookies = credential.get("cookies", [])
        if not cookies:
            return PublishResult(success=False, error="头条凭证缺 cookies")

        if content.exact_approval:
            from playwright.async_api import async_playwright
            kwargs = {"channel": "chrome", "headless": False}
        else:
            async_playwright = get_async_playwright()
            kwargs = get_launch_kwargs()
        result: PublishResult | None = None

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(**kwargs)
                try:
                    ctx = await browser.new_context()
                    await ctx.add_cookies(cookies)
                    page = await ctx.new_page()
                    result = await self._do_publish(page, content)
                finally:
                    await browser.close()
            return result
        except Exception as e:
            if result is not None:
                raw = dict(result.raw_response or {})
                raw["teardown_error"] = type(e).__name__
                return result.model_copy(update={"raw_response": raw})
            return PublishResult(success=False, error=f"头条发布异常: {e}")

    async def health_check(self, account_id: int, credential: dict) -> AccountHealth:
        """轻量探活：打开 profile_v4/index，URL 不含 login/auth 即视为登录态有效。"""
        cookies = credential.get("cookies", [])
        if not cookies:
            return AccountHealth.EXPIRED

        async_playwright = get_async_playwright()
        kwargs = get_launch_kwargs()
        kwargs["headless"] = True

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(**kwargs)
                try:
                    ctx = await browser.new_context()
                    await ctx.add_cookies(cookies)
                    page = await ctx.new_page()
                    await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=30000)
                    await asyncio.sleep(2)
                    url = page.url or ""
                    healthy = bool(
                        url and "login" not in url and "auth" not in url
                    )
                    return AccountHealth.HEALTHY if healthy else AccountHealth.EXPIRED
                finally:
                    await browser.close()
        except Exception:
            return AccountHealth.UNKNOWN

    async def collect_metrics(
        self,
        post_id: str,
        post_url,
        credential: dict,
    ) -> dict:
        """采集头条文章互动数据 —— 复用作品管理后台 navigate 路径（不调第三方 API）。

        闭环：作品管理后台 .article-card 上原本就显示 view/comment/like，
        publish 时已经会去这个页面抓真链（_fetch_post_metadata），
        这里只是用同一套抓取逻辑，按 post_id 匹配卡片采集最新数字。

        失败策略：
          - cookies 缺失 → zeros + raw.error
          - navigate 失败 → zeros + raw.error
          - 卡片未找到（文章已下架/被删/或还没刷出来）→ zeros + raw.not_found=true
        任何分支都返回标准 Metrics 字段，不抛异常——飞轮调度方期望 dict 不期望异常。
        """
        cookies = credential.get("cookies", [])
        if not cookies:
            return {"likes": 0, "comments": 0, "shares": 0, "views": 0,
                    "raw": {"error": "凭证缺 cookies"}}

        async_playwright = get_async_playwright()
        kwargs = get_launch_kwargs()
        kwargs["headless"] = True  # 采集走 headless 不需要窗口

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(**kwargs)
                try:
                    ctx = await browser.new_context()
                    await ctx.add_cookies(cookies)
                    page = await ctx.new_page()
                    metadata = await self._fetch_post_metadata(page, match_post_id=post_id)
                finally:
                    await browser.close()
        except Exception as e:
            return {"likes": 0, "comments": 0, "shares": 0, "views": 0,
                    "raw": {"error": f"collect_metrics exception: {e}"}}

        if not post_id or not metadata or not re.fullmatch(
            r"https://www\.toutiao\.com/item/" + re.escape(str(post_id)) + r"/?(?:\?[^#]*)?", metadata.get("url") or ""
        ):
            # 没找到匹配卡片
            return {"likes": 0, "comments": 0, "shares": 0, "views": 0,
                    "raw": {"not_found": True, "post_id": post_id,
                            "metadata": metadata or {}}}

        if not _has_counts(metadata):
            return {"raw": {"error": "头条作品后台缺少部分指标", "post_id": post_id}}
        return {
            "likes": _parse_count(metadata.get("like_count")),
            "comments": _parse_count(metadata.get("comment_count")),
            "shares": _parse_count(metadata.get("share_count")),
            "views": _parse_count(metadata.get("view_count")),
            "raw": {
                "url": metadata.get("url"),
                "view_count_raw": metadata.get("view_count"),
                "comment_count_raw": metadata.get("comment_count"),
                "like_count_raw": metadata.get("like_count"),
                "share_count_raw": metadata.get("share_count"),
                "publish_time": metadata.get("publish_time"),
            },
        }

    # ---------------- 内部 ----------------

    async def _do_publish(self, page, content: PublishContent) -> PublishResult:
        # markdown 转换 lazy import：声明在 pyproject.toml dependencies，
        # 但万一部署环境漏装，给出清晰错误而不是 import time 直接挂模块
        try:
            projection = self.render_agent_contract_payload(content) if content.exact_approval else {
                "title": content.title, "body_html": _body_html(content.body or ""), "cover": bool(content.images)}
        except ImportError:
            return PublishResult(
                success=False,
                error="缺少 markdown 包（pip install markdown），无法将正文转 HTML 注入 ProseMirror",
            )

        await page.goto(PUBLISH_URL, wait_until="commit", timeout=30000)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=30000)
        except Exception:
            pass
        await _random_delay(2, 3)

        # ---- 标题 ----
        try:
            await page.wait_for_selector(SEL_TITLE_INPUT, timeout=15000)
        except Exception as e:
            return PublishResult(success=False, error=f"未找到标题输入框: {e}")
        try:
            await page.click(SEL_TITLE_INPUT, force=True)
            await _random_delay(1, 2)
        except Exception:
            pass
        await page.fill(SEL_TITLE_INPUT, projection["title"])
        await _random_delay(3, 5)

        # ---- 正文：markdown → HTML → ClipboardEvent paste 进 ProseMirror ----
        html = projection["body_html"]
        try:
            await self._paste_html_to_prosemirror(page, html)
        except Exception as e:
            return PublishResult(success=False, error=f"正文粘贴失败: {e}")
        await _random_delay(4, 6)

        # ---- 封面（图文必备）----
        if content.images:
            ok = await self._upload_cover_via_drawer(page, content.images[0])
            if not ok and content.exact_approval:
                return PublishResult(success=False, retryable=False, error="获批封面未能上传")
            await _random_delay(2, 3)

        if content.exact_approval:
            matches = await page.evaluate("""({title, body_html}) => {
                const expected = document.createElement('div');
                expected.innerHTML = body_html;
                const editor = document.querySelector('.ProseMirror');
                if (!editor || document.querySelector('textarea')?.value !== title) return false;
                // Markdown separates top-level blocks with newlines; ProseMirror omits them.
                // Keep whitespace and markup inside each block, including inline spaces.
                const blocks = parent => Array.from(parent.childNodes)
                    .filter(node => node.nodeType !== Node.TEXT_NODE || node.textContent.trim() ||
                        !node.textContent.includes(String.fromCharCode(10)));
                const wanted = blocks(expected), actual = blocks(editor);
                return wanted.length === actual.length &&
                    wanted.every((node, index) => node.isEqualNode(actual[index]));
            }""", projection)
            if matches is not True:
                return PublishResult(success=False, retryable=False, error="头条编辑器内容与获批稿不一致")

        # ---- 发布第一步：进预览页 ----
        try:
            publish_btn = await page.wait_for_selector(SEL_PUBLISH_BTN, timeout=10000)
        except Exception:
            return PublishResult(success=False, error="未找到「预览并发布」按钮")
        if not publish_btn:
            return PublishResult(success=False, error="未找到「预览并发布」按钮")
        await publish_btn.scroll_into_view_if_needed()
        await _random_delay(1, 2)
        await publish_btn.click()
        await _random_delay(3, 5)

        # ---- 发布第二步：预览页「确认发布」才真发到服务端 ----
        try:
            final_btn = await page.wait_for_selector(SEL_FINAL_CONFIRM_BTN, timeout=15000)
        except Exception:
            return PublishResult(
                success=False,
                error="未找到「确认发布」按钮（预览页加载失败或被风控）",
            )
        if not final_btn:
            return PublishResult(
                success=False,
                error="未找到「确认发布」按钮（预览页加载失败或被风控）",
            )

        url_before = page.url
        accepted = None
        # 「确认发布」是远端写边界；按钮调用后，即便 Playwright 抛错，
        # 平台也可能已经接收请求，必须禁止 fallback/retry。
        try:
            # Only consider a publish POST initiated during this final submission.
            requests = set()
            def track(request):
                if _publish_request(request):
                    requests.add(request)
            page.on("request", track)
            try:
                async with page.expect_response(lambda r: r.request in requests, timeout=15000) as pending:
                    self._journal(content, PublishResult(success=False, retryable=False,
                                  outcome_uncertain=True, error="头条提交中，等待平台回执",
                                  raw_response={"write_started": True}))
                    await final_btn.click()
                response = await pending.value
                post_id = _receipt_id(await response.json()) if response.ok else None
            finally:
                page.remove_listener("request", track)
            if post_id:
                accepted = self._journal(content, PublishResult(success=True, effect_applied=True, retryable=False,
                              platform_post_id=post_id, raw_response={"stage": "submitted", "write_started": True}))
            url_after = page.url

            # 闭环关键：跳到作品管理后台抓真实 /item/{id}/ 链接 + 互动指标快照
            metadata = await self._fetch_post_metadata(page, match_post_id=post_id) if post_id else None
            real_url = metadata.get("url") if metadata else None
            public_match = re.fullmatch(
                r"https://www\.toutiao\.com/item/(\d+)/?(?:\?[^#]*)?",
                real_url or "",
            )
            safe_final_url = self._safe_observation_url(url_after)
            if not post_id:
                return PublishResult(
                    success=False,
                    effect_applied=False,
                    retryable=False,
                    outcome_uncertain=True,
                    error="头条已确认发布但未取得可验证的 post ID/公开 URL；请到平台核验",
                    raw_response={
                        "final_url": safe_final_url,
                        "url_resolved_from_backend": False,
                        "url_changed": url_after != url_before,
                        "initial_metadata": metadata or {},
                        "write_started": True,
                    },
                )
            matched = public_match is not None and public_match.group(1) == post_id
            normalized_url = f"https://www.toutiao.com/item/{post_id}/" if matched else None

            return PublishResult(
                success=True,
                effect_applied=True,
                retryable=False,
                platform_post_id=post_id,
                platform_url=normalized_url,
                raw_response={
                    "final_url": safe_final_url,
                    "real_url": normalized_url,
                    "url_resolved_from_backend": matched,
                    "stage": "submitted",
                    "url_changed": url_after != url_before,
                    "initial_metadata": metadata if matched and _has_counts(metadata) else {},
                    "write_started": True,
                },
            )
        except Exception as exc:
            if accepted is not None:
                return accepted
            return PublishResult(
                success=False,
                effect_applied=False,
                retryable=False,
                outcome_uncertain=True,
                error=f"头条确认发布后状态无法确认: {type(exc).__name__}",
                raw_response={"write_started": True, "url_resolved_from_backend": False, "initial_metadata": {}},
            )

    @staticmethod
    def _safe_observation_url(url: str) -> str:
        try:
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"}:
                return ""
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        except ValueError:
            return ""

    async def _fetch_post_metadata(self, page, match_post_id: str | None = None) -> dict | None:
        """跳到作品管理后台 + 抓 .article-card 上的全字段（真链 + 三个互动数）。

        参数：
          match_post_id: None → 仅用于诊断列表；发布和指标采集传入回执 ID。
                        非空 → 从所有卡片里按 /item/{id}/ 匹配那张（collect_metrics 调用）

        返回 dict 字段（任何字段抓不到时为原始字符串或空串，由 _parse_count 兜底）：
          {url, view_count, comment_count, like_count, share_count, publish_time}
        返回 None：卡片整张找不到 / navigate 失败 / 任意异常。

        失败策略：抓不到/找不到/异常 → 返回 None，**不抛**——
        publish 路径保留提交响应的 ID，
        collect 路径调用方负责降级（返回 zeros + raw.not_found）。
        """
        try:
            await page.goto(
                PROFILE_ARTICLES_URL,
                wait_until="domcontentloaded",
                timeout=20000,
            )
            await page.wait_for_selector(SEL_ARTICLE_CARD, timeout=15000)
            result = await page.evaluate(
                _EXTRACT_CARD_JS,
                {"matchPostId": match_post_id} if match_post_id else {},
            )
            if not result:
                return None
            return result
        except Exception:
            return None

    async def _paste_html_to_prosemirror(self, page, html: str) -> None:
        """把 markdown 转出的 HTML 通过 ClipboardEvent 注入到 ProseMirror。

        逐字 keyboard.type 在头条 ProseMirror 会触发：
          1) 速度被风控；
          2) 格式（粗体/链接/列表）全丢失；
        实测改 paste HTML，ProseMirror 内置的 paste handler 会自动解析格式。
        """
        await page.click(SEL_BODY_EDITOR, force=True)
        await asyncio.sleep(0.5)
        await page.evaluate(
            """(html) => {
                const editor = document.querySelector('.ProseMirror');
                if (!editor) throw new Error('no .ProseMirror');
                editor.focus();
                const dt = new DataTransfer();
                dt.setData('text/html', html);
                dt.setData('text/plain', html.replace(/<[^>]+>/g, ''));
                const ev = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
                editor.dispatchEvent(ev);
            }""",
            html,
        )

    async def _upload_cover_via_drawer(self, page, cover_path: str) -> bool:
        """头条封面上传是抽屉式（实测验证，2026 Q2）：

        流程：点 + 卡片 → 等抽屉 file input → set_input_files →
              等图片上传（~5s）→ 点抽屉「确定」→ 等主页面 .article-cover-images img 真渲染
        """
        try:
            await page.click(SEL_COVER_ADD_PLUS, force=True)
        except Exception:
            return False

        try:
            await page.wait_for_selector(SEL_COVER_DRAWER_FILE_INPUT, timeout=15000)
            await page.set_input_files(
                SEL_COVER_DRAWER_FILE_INPUT, cover_path, timeout=10000
            )
        except Exception:
            return False

        await asyncio.sleep(5)  # 等抽屉里图片上传完成

        try:
            confirm = await page.wait_for_selector(
                SEL_COVER_DRAWER_CONFIRM, timeout=10000
            )
            if not confirm:
                return False
            await confirm.click()
        except Exception:
            return False

        # 等主页面封面真渲染（naturalWidth>0 才算真加载到了，不是占位）
        try:
            await page.wait_for_function(
                "() => { const img = document.querySelector('.article-cover-images img'); "
                "return !!(img && img.complete && img.naturalWidth > 0); }",
                timeout=20000,
            )
            return True
        except Exception:
            return False
