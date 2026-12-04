"""Browser-RPA video Publisher: drive the creator web UI in a real Chrome.

The official publish APIs are closed to individual accounts on all four
platforms (see docs/platform-capabilities.md), so the only automated route
left is a person's own logged-in browser. This publisher drives that browser
with Playwright: it fills the upload form and clicks the platform's own
publish button. It does not call the platform's internal APIs directly, does
not disguise the client and does not try to get past a risk check; if the
platform stops the flow, the result says so.

The session is a persistent Chrome profile, not cookies in a credential:

* run ``scripts/browser_login.py <platform> --account-id <id>`` once, scan
  the QR it saves, and the profile keeps working until the platform expires it;
* the credential may carry ``{"profile": "acc_<id>"}`` to override the name.

Receipt rule: a publish only counts as success when the platform's own submit
response carries a post id (BV id, note id, ...). A toast or a redirect is not
a receipt, and neither is "the page did not show an error".
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..config import settings
from ..core.enums import AccountHealth, ContentType, Platform, PublisherKind
from ..core.schemas import PublishContent, PublishResult
from ..runtime.playwright_factory import get_async_playwright, get_launch_kwargs
from ..runtime.receipts import write_publish_receipt
from .base import PublisherBase

LOGIN_WORDS = ("login", "passport", "sso", "auth")


@dataclass(frozen=True)
class VideoSite:
    """Everything platform-specific lives here; the flow itself is shared.

    Every selector is a tuple of candidates: the platforms rename classes
    every few months, and `scripts/browser_probe.py` dumps the real DOM so a
    stale list is fixed from evidence, not by guessing.
    """

    label: str
    login_url: str
    home_url: str
    upload_url: str
    receipt_paths: tuple[str, ...]  # submit request URLs that carry the post id
    post_url: str  # format string with {post_id}; "" when the platform has none
    video_input: tuple[str, ...]
    title: tuple[str, ...]
    desc: tuple[str, ...]
    tags: tuple[str, ...]
    submit: tuple[str, ...]
    login_wall: tuple[str, ...]
    receipt_id_keys: tuple[str, ...]
    logged_out_markers: tuple[str, ...] = ()  # visible only while logged out
    signed_in_markers: tuple[str, ...] = ()  # positive evidence, where known
    category: tuple[str, ...] = ()  # opener for a required 分区/分类 field
    category_search: tuple[str, ...] = ()
    # A required compliance statement (B站 创作声明). The option is only chosen
    # when the content names it; the flow never guesses what the video is.
    declaration: tuple[str, ...] = ()
    # Cover picker. Checked on B站 2026-11-30: 封面 is required, and without it
    # 立即投稿 fires no request at all, so a missing cover must fail before the
    # submit click instead of becoming an "unknown" outcome.
    cover_required: bool = False
    cover_open: tuple[str, ...] = ()
    cover_upload: tuple[str, ...] = ()
    cover_image_input: tuple[str, ...] = ()
    cover_done: tuple[str, ...] = ()
    cover_sync: tuple[str, ...] = ()  # "sync 4:3 to 16:9" confirmation
    cover_preview: tuple[str, ...] = ()  # present only once the cover is applied
    title_max: int = 80
    desc_max: int = 2000
    tags_max: int = 10


# B站 — the first target. Its list is checked against the real upload page with
# scripts/browser_probe.py before the first canary; nothing here is assumed.
SEL_VIDEO_INPUT = (
    'input[type="file"][accept*="video"]',
    '.upload-wrp input[type="file"]',
    'input[type="file"]',
)
SEL_TITLE = (
    'input.input-val',
    'input[placeholder*="标题"]',
)
SEL_DESC = (
    '.ql-editor',
    'div[contenteditable="true"]',
)
SEL_TAG_INPUT = (
    'input[placeholder*="标签"]',
    'input[placeholder*="回车"]',
)
# Checked 2026-11-29: 立即投稿 is a <span class="submit-add"> inside
# .submit-button-anchor, not a <button>; a button selector never matches.
SEL_SUBMIT = (
    'span.submit-add',
    '.submit-button-anchor .submit-add',
    'span:has-text("立即投稿")',
    'button.submit-add',
    'button:has-text("立即投稿")',
    'button:has-text("发布")',
)
SEL_LOGIN_WALL = (
    '.login-scan__qrcode',
    'input[placeholder*="手机号"]',
)

SITES: dict[Platform, VideoSite] = {
    Platform.BILIBILI: VideoSite(
        label="B站",
        login_url="https://passport.bilibili.com/login?gourl=https%3A%2F%2Fmember.bilibili.com%2F",
        home_url="https://member.bilibili.com/platform/home",
        upload_url="https://member.bilibili.com/platform/upload/video/frame",
        receipt_paths=("/x/vu/web/add",),
        post_url="https://www.bilibili.com/video/{post_id}",
        video_input=SEL_VIDEO_INPUT,
        title=SEL_TITLE,
        desc=SEL_DESC,
        tags=SEL_TAG_INPUT,
        submit=SEL_SUBMIT,
        login_wall=SEL_LOGIN_WALL,
        receipt_id_keys=("bvid",),
        logged_out_markers=('.login-scan__qrcode', 'input[placeholder*="手机号"]'),
        # 分区 is required before 投稿; the exact class names are checked by
        # browser_probe.py once a real session exists.
        category=(
            '.select-controller',
            'div:has-text("分区") [class*="select"]',
            '[class*="partition"] [class*="select"]',
        ),
        category_search=(
            'input[placeholder*="搜索"]',
            'input[placeholder*="分区"]',
        ),
        # Checked 2026-11-29: 创作声明 is a .bcc-select under .statement-main;
        # its options are ul.bcc-select-option-list li.bcc-option.
        declaration=(
            '.statement-main .bcc-select-input-wrap',
            '.statement-main .bcc-select',
            'input[placeholder*="创作声明"]',
        ),
        cover_required=True,
        cover_open=('.cover-module .cover-empty', 'text="添加封面"'),
        cover_upload=('text="拖拽图片或点击上传"', 'text="上传封面"'),
        cover_image_input=(
            'input[type="file"][accept*="image/png"]',
            'input[type="file"][accept*="image"]',
        ),
        cover_done=('button:has-text("完成")', 'text="完成"'),
        cover_sync=('button:has-text("确认同步")', 'text="确认同步"'),
        cover_preview=('.cover-module .cover-img',),
    ),
    # NOT VERIFIED against a real upload page yet: derived from the creator UI
    # as of 2026-11; run browser_probe.py after logging in and fix before use.
    Platform.DOUYIN: VideoSite(
        label="抖音",
        login_url="https://creator.douyin.com/",
        home_url="https://creator.douyin.com/creator-micro/home",
        upload_url="https://creator.douyin.com/creator-micro/content/upload",
        receipt_paths=("/web/api/media/aweme/create",),
        post_url="https://www.douyin.com/video/{post_id}",
        video_input=(
            'input[type="file"][accept*="video"]',
            'input[type="file"]',
        ),
        title=(
            'input[placeholder*="填写作品标题"]',
            'input[placeholder*="标题"]',
        ),
        desc=(
            'div[data-slate-editor="true"]',
            '.zone-container',
            'div[contenteditable="true"]',
        ),
        tags=(),
        submit=(
            'button:has-text("发布")',
            'button[class*="primary"]:has-text("发布")',
        ),
        login_wall=(
            'img[src*="qrcode"]',
            'text=扫码登录',
            'text=验证码登录',
        ),
        receipt_id_keys=("aweme_id", "item_id"),
        logged_out_markers=(
            "#douyin_login_comp_scan_title", "#douyin_login_comp_scan_code_qrcode", "text=扫码登录",
        ),
        # Creator-home indicators also used by the vendored Easel readback.
        signed_in_markers=(
            'button[class*="douyin-creator-master-button"]',
            '#douyin-creator-master-side-upload-wrap button',
        ),
        title_max=30,
        desc_max=1000,
    ),
    # NOT VERIFIED either; same protocol as Douyin.
    Platform.XIAOHONGSHU: VideoSite(
        label="小红书",
        login_url="https://creator.xiaohongshu.com/login",
        home_url="https://creator.xiaohongshu.com/new/home",
        upload_url="https://creator.xiaohongshu.com/publish/publish?source=official",
        receipt_paths=("/web_api/sns/v2/note",),
        post_url="https://www.xiaohongshu.com/explore/{post_id}",
        video_input=(
            'input[type="file"][accept*="video"]',
            'input[type="file"]',
        ),
        title=(
            'input[placeholder*="填写标题"]',
            'input[placeholder*="标题"]',
        ),
        desc=(
            '.ql-editor',
            'div[contenteditable="true"]',
        ),
        tags=(
            'input[placeholder*="话题"]',
        ),
        submit=(
            'button:has-text("发布")',
        ),
        login_wall=(
            '.login-container',
            'img[src*="qrcode"]',
            'text=扫码登录',
        ),
        receipt_id_keys=("note_id", "id"),
        logged_out_markers=("text=短信登录", ".login-container"),
        title_max=20,
        desc_max=1000,
    ),
    # NOT VERIFIED; 视频号 calls the post "动态" and has no public post URL.
    Platform.WECHAT_VIDEO: VideoSite(
        label="视频号",
        login_url="https://channels.weixin.qq.com/login.html",
        home_url="https://channels.weixin.qq.com/platform",
        upload_url="https://channels.weixin.qq.com/platform/post/create",
        receipt_paths=("/cgi-bin/mmfinderassistant-bin/post/post_create",),
        post_url="",
        video_input=(
            'input[type="file"][accept*="video"]',
            'input[type="file"]',
        ),
        title=(
            'input[placeholder*="标题"]',
        ),
        desc=(
            '.input-editor',
            'div[contenteditable="true"]',
        ),
        tags=(
            'input[placeholder*="话题"]',
        ),
        submit=(
            'button:has-text("发表")',
        ),
        login_wall=(
            '.login-container',
            'img[src*="qrcode"]',
            'text=扫码登录',
        ),
        receipt_id_keys=("objectId", "object_id"),
        logged_out_markers=('iframe[src*="qrconnect"]', "text=登录视频号助手"),
        title_max=16,
        desc_max=1000,
    ),
}

TITLE_MAX = 80
DESC_MAX = 2000
MAX_VIDEO_BYTES = 8 * 1024**3


def _is_login_url(url: str) -> bool:
    lowered = url.lower()
    return any(word in lowered for word in LOGIN_WORDS)


def _profile_dir(platform: Platform, account_id: int, credential: dict) -> Path:
    name = str(credential.get("profile") or f"acc_{account_id}")
    if "/" in name or "\\" in name or name in {".", ".."}:
        raise ValueError("credential.profile 只能是目录名")
    directory = Path(settings.data_dir) / "browser_profiles" / f"{platform.value.lower()}_{name}"
    directory.mkdir(parents=True, exist_ok=True)
    # The profile holds live session cookies, so keep it owner-only.
    directory.chmod(0o700)
    return directory


async def _first(page: Any, selectors: tuple[str, ...], timeout_ms: int = 8_000) -> Any:
    """Return the first visible locator among the candidates, or raise."""
    last_error: Exception | None = None
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            await locator.wait_for(state="visible", timeout=timeout_ms)
            return locator
        except Exception as exc:  # noqa: BLE001 - try the next candidate
            last_error = exc
    raise TimeoutError(f"没有找到可见元素：{', '.join(selectors)}") from last_error


async def _is_visible(page: Any, selectors: tuple[str, ...], timeout_ms: int = 1_500) -> bool:
    """True when any candidate is visible right now; never raises."""
    try:
        await _first(page, selectors, timeout_ms=timeout_ms)
        return True
    except TimeoutError:
        return False


async def _is_logged_out(page: Any, site: VideoSite) -> bool:
    """True while a marker that only exists on the logged-out page is visible.

    URL substrings cannot be used: Douyin's logged-out page is the site root,
    so "no 'login' in the URL" would call an expired profile healthy.
    """
    for marker in site.logged_out_markers:
        try:
            if await page.locator(marker).first.is_visible():
                return True
        except Exception:  # noqa: BLE001 - an unreadable marker is not proof
            continue
    return False


async def creator_home_health(page: Any, site: VideoSite) -> AccountHealth:
    if await _is_logged_out(page, site):
        return AccountHealth.EXPIRED
    if not site.signed_in_markers:
        return AccountHealth.HEALTHY
    if urlsplit(page.url).hostname != urlsplit(site.home_url).hostname:
        return AccountHealth.UNKNOWN
    if await _is_visible(page, site.signed_in_markers, timeout_ms=3_000):
        if not await _is_logged_out(page, site):
            return AccountHealth.HEALTHY
    if await _is_logged_out(page, site):
        return AccountHealth.EXPIRED
    return AccountHealth.UNKNOWN


async def _first_attached(page: Any, selectors: tuple[str, ...], timeout_ms: int = 8_000) -> Any:
    """Return the first attached locator among the candidates, or raise.

    File inputs are usually hidden behind a styled button (`display:none`), so
    ``state="visible"`` never matches even though ``set_input_files`` works.
    """
    last_error: Exception | None = None
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            await locator.wait_for(state="attached", timeout=timeout_ms)
            return locator
        except Exception as exc:  # noqa: BLE001 - try the next candidate
            last_error = exc
    raise TimeoutError(f"没有找到上传控件：{', '.join(selectors)}") from last_error


# Dropdown items, most specific first. B站's 分区 list is
# div.drop-list-v2-item; 创作声明 uses li.bcc-option; both render the option's
# label as their own text, so matching on text avoids pinning a class name.
CATEGORY_OPTION_TEMPLATES = (
    'div.drop-list-v2-item:has-text("{name}")',
    'li.bcc-option:has-text("{name}")',
    'li:has-text("{name}")',
    '[class*="drop-list"] [class*="item"]:has-text("{name}")',
    'text="{name}"',
)
DECLARATION_OPTION_TEMPLATES = (
    'li.bcc-option:has-text("{name}")',
    '[class*="option-list"] li:has-text("{name}")',
    'text="{name}"',
)


async def _click_option(
    page: Any,
    name: str,
    selector_templates: tuple[str, ...] = CATEGORY_OPTION_TEMPLATES,
) -> bool:
    """Click the visible dropdown option whose text contains ``name``."""
    if '"' in name:
        # The selectors are CSS strings; a quote would need escaping rules this
        # helper does not implement. Category/declaration names never need one.
        raise ValueError("选项名里不能有英文双引号")
    for template in selector_templates:
        candidate = page.locator(template.format(name=name)).first
        try:
            if not await candidate.count():
                continue
            await candidate.click(timeout=5_000)
            return True
        except Exception:  # noqa: BLE001 - try the next candidate shape
            continue
    return False


async def _human_pause(low: float = 0.4, high: float = 1.2) -> None:
    """A short pause between field edits, so the form's own validation settles."""
    await asyncio.sleep(random.uniform(low, high))


class BrowserVideoPublisher(PublisherBase):
    """One class for every platform: the platform is a constructor argument."""

    kind = PublisherKind.BROWSER_RPA

    def __init__(self, platform: Platform) -> None:
        if platform not in SITES:
            raise ValueError(f"{platform} 还没有浏览器发布实现")
        self.platform = platform
        self.site = SITES[platform]

    async def login(self, account_id: int, credential: dict) -> bool:
        """Verify the stored profile still has a session; never opens a QR here.

        The QR needs a person to scan, so it belongs in the CLI
        (``scripts/browser_login.py``). This only answers "is this profile
        usable right now", which is what the API's login action means for
        every other adapter.
        """
        if await self.health_check(account_id, credential) != AccountHealth.HEALTHY:
            return False
        if not credential.get("profile"):
            credential["profile"] = f"acc_{account_id}"
        return True

    async def health_check(self, account_id: int, credential: dict) -> AccountHealth:
        try:
            directory = _profile_dir(self.platform, account_id, credential)
            if self.platform == Platform.DOUYIN and not any(directory.iterdir()):
                return AccountHealth.UNKNOWN
            async_playwright = get_async_playwright()
            async with async_playwright() as p:
                context = await p.chromium.launch_persistent_context(
                    str(directory), **_context_kwargs()
                )
                try:
                    page = context.pages[0] if context.pages else await context.new_page()
                    response = await page.goto(
                        self.site.home_url, wait_until="domcontentloaded", timeout=45_000
                    )
                    if self.platform == Platform.DOUYIN and (response is None or not response.ok):
                        return AccountHealth.UNKNOWN
                    await page.wait_for_timeout(2_000)
                    return await creator_home_health(page, self.site)
                finally:
                    await context.close()
        except Exception:  # noqa: BLE001 - unknown, not a verdict about the account
            return AccountHealth.UNKNOWN

    async def publish(
        self,
        account_id: int,
        credential: dict,
        content: PublishContent,
    ) -> PublishResult:
        return await self._run(account_id, credential, content)

    async def prepare(
        self,
        account_id: int,
        credential: dict,
        content: PublishContent,
        evidence_dir: Path | None = None,
    ) -> PublishResult:
        """Fill the upload form and stop before 投稿; nothing is published.

        This is how a new platform's selectors are checked against the real
        page: the steps that succeeded (or failed) come back in raw_response
        and a screenshot is saved when ``evidence_dir`` is given.
        """
        return await self._run(account_id, credential, content, True, evidence_dir)

    async def _run(
        self,
        account_id: int,
        credential: dict,
        content: PublishContent,
        prepare_only: bool = False,
        evidence_dir: Path | None = None,
    ) -> PublishResult:
        if content.content_type != ContentType.VIDEO:
            return PublishResult(success=False, effect_applied=False, error="这个发布器只发视频")
        video = self._local_video(content)
        if isinstance(video, PublishResult):
            return video
        directory = _profile_dir(self.platform, account_id, credential)
        if not any(directory.iterdir()):
            # A precondition failure, not a write: nothing was sent, so the
            # worker may try the next Publisher (SAU) for this account. The
            # operator still has to run browser_login.py for this adapter.
            return PublishResult(
                success=False,
                effect_applied=False,
                retryable=True,
                error=f"{self.site.label}的登录会话不存在：先运行 scripts/browser_login.py",
            )
        async_playwright = get_async_playwright()
        result: PublishResult | None = None
        try:
            async with async_playwright() as p:
                context = await p.chromium.launch_persistent_context(
                    str(directory), **_context_kwargs()
                )
                try:
                    page = context.pages[0] if context.pages else await context.new_page()
                    result = await self._do_publish(
                        page, content, video, prepare_only, evidence_dir
                    )
                finally:
                    await context.close()
            return result
        except Exception as exc:  # noqa: BLE001 - worker must not see a raw exception
            if result is not None:
                raw = dict(result.raw_response or {})
                raw["teardown_error"] = type(exc).__name__
                return result.model_copy(update={"raw_response": raw})
            # Every post-click failure is handled inside _do_publish with an
            # explicit uncertain result, so anything reaching here happened
            # before the submit button was clicked.
            return PublishResult(
                success=False,
                effect_applied=False,
                retryable=True,
                error=f"{self.site.label}浏览器流程在提交前中断：{exc.__class__.__name__}",
            )

    @staticmethod
    def _local_video(content: PublishContent) -> Path | PublishResult:
        if len(content.videos) != 1:
            return PublishResult(
                success=False, effect_applied=False, error="视频发布需要且只需要一个本地视频文件"
            )
        path = Path(content.videos[0])
        if not path.is_file():
            return PublishResult(
                success=False, effect_applied=False, error="视频文件不存在（只接受本地文件）"
            )
        if path.stat().st_size > MAX_VIDEO_BYTES:
            return PublishResult(success=False, effect_applied=False, error="视频文件超过 8 GiB")
        return path

    async def _do_publish(
        self,
        page: Any,
        content: PublishContent,
        video: Path,
        prepare_only: bool = False,
        evidence_dir: Path | None = None,
    ) -> PublishResult:
        steps: dict[str, Any] = {}
        try:
            response = await page.goto(
                self.site.upload_url, wait_until="domcontentloaded", timeout=60_000
            )
            await page.wait_for_timeout(3_000)
            if _is_login_url(page.url) or (
                self.platform == Platform.DOUYIN and await _is_logged_out(page, self.site)
            ):
                # Same as a missing profile: the upload page was only read, so
                # no write happened and a fallback Publisher may still work.
                return PublishResult(
                    success=False,
                    effect_applied=False,
                    retryable=True,
                    error=f"{self.site.label}登录态已失效：重新运行 scripts/browser_login.py",
                )
            if self.platform == Platform.DOUYIN and (
                response is None or not response.ok
                or urlsplit(page.url).hostname != urlsplit(self.site.upload_url).hostname
            ):
                raise RuntimeError("无法确认抖音上传页")
            steps["upload_page"] = True

            upload = await _first_attached(page, self.site.video_input, timeout_ms=20_000)
            await upload.set_input_files(str(video))
            steps["file_set"] = True

            # The form only renders once the browser has read the file; a big
            # video takes a while before the title field exists.
            title = await _first(page, self.site.title, timeout_ms=180_000)
            await title.fill(content.title[: self.site.title_max])
            steps["title"] = True
            await _human_pause()

            try:
                description = await _first(page, self.site.desc, timeout_ms=20_000)
                await description.click()
                await description.fill(content.body[: self.site.desc_max])
                steps["desc"] = True
            except TimeoutError:
                if self.platform == Platform.DOUYIN and content.body:
                    raise
                steps["desc"] = "no-editor"

            if self.site.tags:
                for tag in content.tags[: self.site.tags_max]:
                    try:
                        tag_input = await _first(page, self.site.tags, timeout_ms=5_000)
                        await tag_input.fill(tag)
                        await tag_input.press("Enter")
                        await _human_pause(0.2, 0.5)
                    except TimeoutError:
                        steps["tags"] = "no-tag-input"
                        break
                else:
                    steps["tags"] = len(content.tags[: self.site.tags_max])
            else:
                steps["tags"] = "platform-has-no-tag-field"

            await self._set_category(page, content, steps)
            await self._set_declaration(page, content, steps)
            await self._set_cover(page, content, steps)
            await _human_pause(0.5, 1.0)

            if prepare_only:
                if evidence_dir is not None:
                    evidence_dir.mkdir(parents=True, exist_ok=True)
                    try:
                        await page.screenshot(
                            path=str(evidence_dir / "filled.png"), full_page=True
                        )
                        steps["screenshot"] = str(evidence_dir / "filled.png")
                    except Exception as exc:  # noqa: BLE001 - evidence is best effort
                        steps["screenshot"] = f"failed:{exc.__class__.__name__}"
                return PublishResult(
                    success=False,
                    effect_applied=False,
                    retryable=False,
                    error=f"{self.site.label}表单已填好，未提交（prepare 模式）",
                    raw_response={"write_started": False, "prepared": True, "steps": steps},
                )

            if self.site.cover_required and steps.get("cover") is not True:
                # Verified on B站: with no cover, 立即投稿 does nothing and no
                # request is sent. That is "not submitted", not "unknown".
                return PublishResult(
                    success=False,
                    effect_applied=False,
                    retryable=True,
                    error=(
                        f"{self.site.label}现在要求封面：在 content.extra['cover'] "
                        "里给一张本地图片（如封面图）"
                    ),
                    raw_response={"write_started": False, "steps": steps},
                )

            submit = await _first(page, self.site.submit, timeout_ms=15_000)
            if self.platform == Platform.DOUYIN:
                await submit.click(trial=True, timeout=180_000)
        except Exception as exc:  # noqa: BLE001 - nothing was submitted yet
            return PublishResult(
                success=False,
                effect_applied=False,
                retryable=True,
                error=f"{self.site.label}填表在提交前中断：{type(exc).__name__}",
                raw_response={"write_started": False, "steps": steps},
            )
        clicked = False
        try:
            async with page.expect_response(
                self._matches_submit_response,
                timeout=120_000,
            ) as pending:
                # The button is disabled while the video is still being read;
                # click() waits for actionability, so a failure here means the
                # form never became submittable and nothing was written.
                # An error during the actual Douyin click may happen after
                # dispatch. Only the preceding actionability trial is read-only.
                clicked = self.platform == Platform.DOUYIN
                await submit.click(timeout=180_000)
                clicked = True
            response = await pending.value
            payload = await response.json()
        except Exception as exc:  # noqa: BLE001 - distinguish "no click" from "click landed"
            if not clicked:
                return PublishResult(
                    success=False,
                    effect_applied=False,
                    retryable=True,
                    error=f"{self.site.label}投稿按钮一直不可用：{exc.__class__.__name__}",
                    raw_response={"write_started": False, "steps": steps, "receipt": "not-submitted"},
                )
            return PublishResult(
                success=False,
                effect_applied=False,
                retryable=False,
                outcome_uncertain=True,
                error=f"{self.site.label}提交后没有拿到回执：{exc.__class__.__name__}",
                raw_response={"write_started": True, "steps": steps, "receipt": "missing"},
            )
        if self.platform == Platform.DOUYIN:
            return self._douyin_receipt(response, payload, content, steps)
        receipt = _receipt_id(payload, self.site.receipt_id_keys)
        if receipt is None:
            return PublishResult(
                success=False,
                effect_applied=True,
                retryable=False,
                outcome_uncertain=True,
                error=f"{self.site.label}提交返回了但没有稿件 ID：{_receipt_message(payload)}",
                raw_response={"write_started": True, "steps": steps, "receipt": "no-id"},
            )
        post_url = self.site.post_url.format(post_id=receipt) if self.site.post_url else None
        return PublishResult(
            success=True,
            effect_applied=True,
            retryable=False,
            platform_post_id=receipt,
            platform_url=post_url,
            raw_response={"steps": steps, "receipt": "id"},
        )

    def _matches_submit_response(self, response: Any) -> bool:
        if self.platform != Platform.DOUYIN:
            return any(path in response.url for path in self.site.receipt_paths)
        url = urlsplit(response.url)
        return (
            url.scheme == "https"
            and url.netloc == urlsplit(self.site.upload_url).netloc
            and response.request.method == "POST"
            and url.path.rstrip("/") in self.site.receipt_paths
        )

    def _douyin_receipt(self, response, payload, content, steps) -> PublishResult:
        # The browser route is experimental. Conflicting or unrecognized
        # responses may follow a real submission and must suppress fallback.
        raw = {"write_started": True, "steps": steps}
        code = payload.get("status_code") if isinstance(payload, dict) else None
        post_id = _receipt_id(payload, self.site.receipt_id_keys)
        if (
            response.ok and type(code) is int and code == 0
            and post_id and len(post_id) <= 128 and post_id.isascii() and post_id.isdecimal()
        ):
            result = PublishResult(
                success=True,
                effect_applied=True,
                retryable=False,
                platform_post_id=post_id,
                platform_url=self.site.post_url.format(post_id=post_id),
                raw_response={**raw, "stage": "submitted", "receipt": "id"},
            )
            write_publish_receipt(
                job_id=content.job_id, operation_id=content.operation_id,
                publisher_kind=self.kind.value, result=result,
            )
            return result
        return PublishResult(
            success=False,
            effect_applied=False,
            retryable=False,
            outcome_uncertain=True,
            error="抖音投稿回执无法确认受理结果，请到创作者中心核对",
            raw_response={**raw, "receipt": "unconfirmed", "http_status": response.status,
                          "status_code": code if type(code) is int else None},
        )

    async def _set_category(self, page: Any, content: PublishContent, steps: dict) -> None:
        """Choose the required category (B站 分区) when the site has one.

        ``content.extra["category"]`` or ``extra["tid_name"]`` names it; the
        option is picked by visible text after optionally searching for it.
        ``extra["category_parent"]`` selects a top-level group first, for sites
        whose picker opens on the group and then lists its children.
        A missing category is not fatal here: the submit button stays disabled
        and the publish call reports a definite, retryable failure.
        """
        extra = content.extra if isinstance(content.extra, dict) else {}
        name = extra.get("category") or extra.get("tid_name")
        if not name or not self.site.category:
            steps["category"] = "none"
            return
        try:
            opener = await _first(page, self.site.category, timeout_ms=8_000)
            await opener.click()
            await page.wait_for_timeout(500)
            if self.site.category_search:
                try:
                    box = await _first(page, self.site.category_search, timeout_ms=3_000)
                    await box.fill(str(name))
                    await page.wait_for_timeout(800)
                except TimeoutError:
                    pass
            if await _click_option(page, str(name)):
                steps["category"] = str(name)
                return
            parent = extra.get("category_parent")
            if parent and await _click_option(page, str(parent)):
                await page.wait_for_timeout(800)
                if await _click_option(page, str(name)):
                    steps["category"] = str(name)
                    return
                # The site only exposes the group level (checked on B站's new
                # upload page 2026-11-29); the group is the closest choice.
                steps["category"] = f"{parent}（无二级 {name}）"
                return
            raise TimeoutError(f"没有找到分区：{name}")
        except Exception as exc:  # noqa: BLE001 - recorded, submit will judge
            steps["category"] = f"failed:{exc.__class__.__name__}"

    async def _set_declaration(self, page: Any, content: PublishContent, steps: dict) -> None:
        """Pick the compliance statement (B站 创作声明) the content names.

        The declaration is a statement about the video, so it is never
        inferred: only ``content.extra["declaration"]``, matched verbatim
        against a visible option, is clicked. If it is required and unset the
        submit button stays disabled, and the publish result says so.
        """
        extra = content.extra if isinstance(content.extra, dict) else {}
        name = extra.get("declaration")
        if not name or not self.site.declaration:
            steps["declaration"] = "none"
            return
        try:
            opener = await _first(page, self.site.declaration, timeout_ms=8_000)
            await opener.click()
            await page.wait_for_timeout(400)
            clicked = await _click_option(
                page, str(name), selector_templates=DECLARATION_OPTION_TEMPLATES
            )
            if not clicked:
                raise TimeoutError(f"没有找到声明选项：{name}")
            steps["declaration"] = str(name)
        except Exception as exc:  # noqa: BLE001 - recorded, submit will judge
            steps["declaration"] = f"failed:{exc.__class__.__name__}"

    async def _set_cover(self, page: Any, content: PublishContent, steps: dict) -> None:
        """Upload the cover through the site's own picker, when one is configured.

        The flow was checked on B站 2026-11-30: 添加封面 opens 封面制作; the image
        goes in through a hidden input; 完成 asks whether to sync the 4:3 cover
        to 16:9 and needs a second 完成 after that. ``steps["cover"]`` is only
        True once the slot shows an image, because the submit button silently
        ignores the click when the cover is still empty.
        """
        cover = content.extra.get("cover") if isinstance(content.extra, dict) else None
        if not cover or not Path(str(cover)).is_file():
            steps["cover"] = "none"
            return
        if not self.site.cover_open:
            steps["cover"] = "unsupported"
            return
        try:
            opener = await _first(page, self.site.cover_open, timeout_ms=8_000)
            await opener.click()
            await page.wait_for_timeout(1_200)
            upload_zone = await _first(page, self.site.cover_upload, timeout_ms=8_000)
            await upload_zone.click()
            await page.wait_for_timeout(500)
            image_input = await _first_attached(
                page, self.site.cover_image_input, timeout_ms=8_000
            )
            await image_input.set_input_files(str(cover))
            # Preview generation takes a moment; 完成 before it no-ops.
            await page.wait_for_timeout(3_000)
            done = await _first(page, self.site.cover_done, timeout_ms=8_000)
            await done.click()
            await page.wait_for_timeout(1_200)
            if self.site.cover_sync and await _is_visible(page, self.site.cover_sync):
                sync = await _first(page, self.site.cover_sync, timeout_ms=2_000)
                await sync.click()
                await page.wait_for_timeout(1_500)
            if await _is_visible(page, self.site.cover_done):
                done_again = await _first(page, self.site.cover_done, timeout_ms=2_000)
                await done_again.click()
                await page.wait_for_timeout(1_500)
            if not await _is_visible(page, self.site.cover_preview):
                raise TimeoutError("封面没有出现在已选封面槽里")
            steps["cover"] = True
        except Exception as exc:  # noqa: BLE001 - recorded; a required cover gates submit
            steps["cover"] = f"skipped:{exc.__class__.__name__}"


def _context_kwargs() -> dict:
    """Launch options for a persistent context, shared by login and publish."""
    kwargs = get_launch_kwargs()
    kwargs.setdefault("locale", "zh-CN")
    kwargs.setdefault("viewport", {"width": 1440, "height": 900})
    return kwargs


RECEIPT_ID_KEYS = ("bvid", "note_id", "item_id", "photo_id", "object_id", "aweme_id")


def _receipt_id(payload: Any, keys: tuple[str, ...] = RECEIPT_ID_KEYS) -> str | None:
    """Pull a post id out of the platform's own submit response.

    The id may sit under ``data`` (B站, 小红书) or at the top level (抖音's
    ``aweme_id``); both are the platform's own answer, not a UI signal.
    """
    if not isinstance(payload, dict):
        return None
    for container in (payload.get("data"), payload):
        if not isinstance(container, dict):
            continue
        for key in keys:
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _receipt_message(payload: Any) -> str:
    """A short, credential-free description of a submit response."""
    if not isinstance(payload, dict):
        return "响应不是 JSON 对象"
    code = payload.get("code", payload.get("result"))
    message = payload.get("message", payload.get("message_text", ""))
    return f"code={code} message={str(message)[:80]}"


__all__ = [
    "BrowserVideoPublisher",
    "SITES",
    "VideoSite",
]
