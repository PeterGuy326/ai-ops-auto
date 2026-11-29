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

from ..config import settings
from ..core.enums import AccountHealth, ContentType, Platform, PublisherKind
from ..core.schemas import PublishContent, PublishResult
from ..runtime.playwright_factory import get_async_playwright, get_launch_kwargs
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
    category: tuple[str, ...] = ()  # opener for a required 分区/分类 field
    category_search: tuple[str, ...] = ()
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
SEL_SUBMIT = (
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
        logged_out_markers=("#douyin_login_comp_scan_title", "text=扫码登录"),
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
        directory = _profile_dir(self.platform, account_id, credential)
        async_playwright = get_async_playwright()
        try:
            async with async_playwright() as p:
                context = await p.chromium.launch_persistent_context(
                    str(directory), **_context_kwargs()
                )
                try:
                    page = context.pages[0] if context.pages else await context.new_page()
                    await page.goto(self.site.home_url, wait_until="domcontentloaded", timeout=45_000)
                    await page.wait_for_timeout(3_000)
                    logged_in = not await _is_logged_out(page, self.site)
                finally:
                    await context.close()
        except Exception:  # noqa: BLE001 - a broken profile is just "not logged in"
            return False
        credential["profile"] = directory.name.removeprefix(f"{self.platform.value.lower()}_")
        return logged_in

    async def health_check(self, account_id: int, credential: dict) -> AccountHealth:
        directory = _profile_dir(self.platform, account_id, credential)
        async_playwright = get_async_playwright()
        try:
            async with async_playwright() as p:
                context = await p.chromium.launch_persistent_context(
                    str(directory), **_context_kwargs()
                )
                try:
                    page = context.pages[0] if context.pages else await context.new_page()
                    await page.goto(self.site.home_url, wait_until="domcontentloaded", timeout=45_000)
                    await page.wait_for_timeout(2_000)
                    if await _is_logged_out(page, self.site):
                        return AccountHealth.EXPIRED
                    return AccountHealth.HEALTHY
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
        await page.goto(self.site.upload_url, wait_until="domcontentloaded", timeout=60_000)
        await page.wait_for_timeout(3_000)
        if _is_login_url(page.url):
            # Same as a missing profile: the upload page was only read, so no
            # write happened and a fallback Publisher may still work.
            return PublishResult(
                success=False,
                effect_applied=False,
                retryable=True,
                error=f"{self.site.label}登录态已失效：重新运行 scripts/browser_login.py",
            )
        steps: dict[str, Any] = {"upload_page": True}

        upload = await _first(page, self.site.video_input, timeout_ms=20_000)
        await upload.set_input_files(str(video))
        steps["file_set"] = True

        # The form only renders once the browser has read the file; a big video
        # takes a while before the title field exists.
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
        await self._set_cover(page, content, steps)
        await _human_pause(0.5, 1.0)

        if prepare_only:
            if evidence_dir is not None:
                evidence_dir.mkdir(parents=True, exist_ok=True)
                try:
                    await page.screenshot(path=str(evidence_dir / "filled.png"), full_page=True)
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

        submit = await _first(page, self.site.submit, timeout_ms=15_000)
        clicked = False
        try:
            async with page.expect_response(
                lambda response: any(path in response.url for path in self.site.receipt_paths),
                timeout=120_000,
            ) as pending:
                # The button is disabled while the video is still being read;
                # click() waits for actionability, so a failure here means the
                # form never became submittable and nothing was written.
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

    async def _set_category(self, page: Any, content: PublishContent, steps: dict) -> None:
        """Choose the required category (B站 分区) when the site has one.

        ``content.extra["category"]`` or ``extra["tid_name"]`` names it; the
        option is picked by visible text after optionally searching for it.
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
            option = page.locator(f'li:has-text("{name}")').first
            if not await option.count():
                option = page.locator(f'text="{name}"').first
            await option.click(timeout=5_000)
            steps["category"] = True
        except Exception as exc:  # noqa: BLE001 - recorded, submit will judge
            steps["category"] = f"failed:{exc.__class__.__name__}"

    async def _set_cover(self, page: Any, content: PublishContent, steps: dict) -> None:
        cover = content.extra.get("cover") if isinstance(content.extra, dict) else None
        if not cover or not Path(str(cover)).is_file():
            steps["cover"] = "none"
            return
        try:
            opener = page.locator('.cover-upload, [class*="cover"] button').first
            if await opener.count():
                await opener.click(timeout=5_000)
                await page.wait_for_timeout(800)
            image_input = page.locator('input[type="file"][accept*="image"]').first
            await image_input.wait_for(state="attached", timeout=8_000)
            await image_input.set_input_files(str(cover))
            steps["cover"] = True
        except Exception as exc:  # noqa: BLE001 - a cover is optional on every platform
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
