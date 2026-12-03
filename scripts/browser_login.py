#!/usr/bin/env python
"""Log a browser profile into one platform's creator centre by QR scan.

    python scripts/browser_login.py bilibili --profile main

The browser runs headless, so the login QR is saved as a PNG in a folder you
can open from Windows. Scan it with the platform's own app; this script waits
until the session is established and then deletes the image. The session
(cookies) stays in ``data/browser_profiles/<platform>_<profile>/`` and every
later run reuses it.

Nothing is uploaded or published here. Exit codes: 0 = logged in,
1 = the scan timed out or the browser failed, 2 = usage problem.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from playwright.async_api import BrowserContext, Page, TimeoutError as PlaywrightTimeout  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

from ai_ops.config import settings  # noqa: E402
from ai_ops.core.enums import AccountHealth, Platform  # noqa: E402
from ai_ops.publishers.browser_video import SITES, creator_home_health  # noqa: E402
from ai_ops.runtime.playwright_factory import get_launch_kwargs  # noqa: E402

PROFILE_ROOT = Path(settings.data_dir) / "browser_profiles"
QR_DIR = Path("/mnt/c/Users/huyz/Downloads/视频号素材/_登录二维码")
QR_REFRESH_SECONDS = 45.0


@dataclass(frozen=True)
class LoginSpec:
    """Where the QR lives and how to tell that the scan is still needed.

    ``logout_markers`` are the elements that are only on the logged-out page.
    They are more reliable than the URL: Douyin's login page lives at the site
    root, so a substring test on the URL would call it "already logged in".
    ``qr_frame`` is set when the QR sits inside an iframe (WeChat OAuth).
    """

    label: str
    login_url: str
    qr_selector: str
    logout_markers: tuple[str, ...]
    home_url: str  # opened once logged in; it must not come back to a login page
    qr_frame: str | None = None


SPECS: dict[str, LoginSpec] = {
    "bilibili": LoginSpec(
        label="B站",
        login_url="https://passport.bilibili.com/login?gourl=https%3A%2F%2Fmember.bilibili.com%2F",
        qr_selector=".login-scan__qrcode",
        logout_markers=(".login-scan__qrcode",),
        home_url="https://member.bilibili.com/platform/home",
    ),
    # Verified 2026-11-29 against the live page: the QR is an <img> inside
    # #douyin_login_comp_scan_code_qrcode; the "扫码登录" title marks login.
    "douyin": LoginSpec(
        label="抖音",
        login_url="https://creator.douyin.com/",
        qr_selector="#douyin_login_comp_scan_code_qrcode img",
        logout_markers=("#douyin_login_comp_scan_title",),
        home_url="https://creator.douyin.com/creator-micro/home",
    ),
    # NOT verified: cp.kuaishou.com/profile is currently a marketing page here.
    "kuaishou": LoginSpec(
        label="快手",
        login_url="https://cp.kuaishou.com/profile",
        qr_selector=".qrcode-img",
        logout_markers=("text=扫码登录", ".qrcode-img"),
        home_url="https://cp.kuaishou.com/profile",
    ),
    # creator.xiaohongshu.com/login offers SMS login only (checked 2026-11-29);
    # the main site refuses this network with "当前网络存在风险" (300012). There
    # is no QR to scan here — use a network/account the platform accepts.
    "xiaohongshu": LoginSpec(
        label="小红书",
        login_url="https://creator.xiaohongshu.com/login",
        qr_selector=".qrcode-img",
        logout_markers=("text=短信登录",),
        home_url="https://creator.xiaohongshu.com/new/home",
    ),
    # Verified 2026-11-29: the QR is rendered by open.weixin.qq.com in an
    # iframe, so the selector is evaluated inside that frame.
    "wechat_video": LoginSpec(
        label="视频号",
        login_url="https://channels.weixin.qq.com/login.html",
        qr_selector="img.qrcode",
        logout_markers=('iframe[src*="qrconnect"]',),
        home_url="https://channels.weixin.qq.com/platform",
        qr_frame='iframe[src*="qrconnect"]',
    ),
}


def profile_name(args: argparse.Namespace) -> str:
    """The publisher derives ``acc_<id>`` from the account id; match it here."""
    if args.account_id is not None:
        return f"acc_{args.account_id}"
    return args.profile


def profile_dir(platform: str, name: str) -> Path:
    return PROFILE_ROOT / f"{platform}_{name}"


def qr_path(platform: str) -> Path:
    QR_DIR.mkdir(parents=True, exist_ok=True)
    return QR_DIR / f"{platform}.png"


async def is_logged_out(page: Page, spec: LoginSpec) -> bool:
    """True while any logged-out marker is visible (the QR is still needed)."""
    for marker in spec.logout_markers:
        try:
            if await page.locator(marker).first.is_visible():
                return True
        except Exception:  # noqa: BLE001 - a marker that cannot be read is not proof
            continue
    return False


async def is_logged_in(page: Page, platform: str, spec: LoginSpec) -> bool:
    if platform == "douyin":
        return await creator_home_health(page, SITES[Platform.DOUYIN]) == AccountHealth.HEALTHY
    return not await is_logged_out(page, spec)


def qr_locator(page: Page, spec: LoginSpec):
    root = page.frame_locator(spec.qr_frame) if spec.qr_frame else page
    return root.locator(spec.qr_selector).first


async def take_qr(page: Page, platform: str, spec: LoginSpec, timeout_ms: int = 30_000) -> Path:
    """Screenshot the QR element. A refreshed QR replaces the previous image."""
    target = qr_path(platform)
    locator = qr_locator(page, spec)
    await locator.wait_for(state="visible", timeout=timeout_ms)
    await locator.screenshot(path=str(target))
    return target


async def refresh_if_expired(page: Page, spec: LoginSpec) -> bool:
    """Click the QR area when the platform says the code has expired.

    The page keeps showing the dead code until someone clicks it; without this
    a long wait would keep screenshotting an "expired" image forever.
    """
    try:
        if not await page.get_by_text("二维码失效").first.is_visible():
            return False
    except Exception:  # noqa: BLE001 - no overlay text is the normal case
        return False
    try:
        await qr_locator(page, spec).click(force=True, timeout=5_000)
        await page.wait_for_timeout(1_500)
        return True
    except Exception:  # noqa: BLE001 - clicking is best effort in a headed window too
        return False


async def wait_for_scan(page: Page, platform: str, spec: LoginSpec, timeout: float) -> bool:
    """Poll until login is confirmed, refreshing the QR as it ages.

    ``timeout <= 0`` waits until someone scans; the QR keeps refreshing.
    """
    deadline = None if timeout <= 0 else time.monotonic() + timeout
    shot_at = time.monotonic()
    while deadline is None or time.monotonic() < deadline:
        await asyncio.sleep(2)
        if await is_logged_in(page, platform, spec):
            return True
        if time.monotonic() - shot_at >= QR_REFRESH_SECONDS:
            await refresh_if_expired(page, spec)
            try:
                await take_qr(page, platform, spec, timeout_ms=10_000)
                shot_at = time.monotonic()
            except PlaywrightTimeout:
                pass  # the page is between QRs; try again next tick
    return False


async def run(
    platform: str, spec: LoginSpec, profile: str, timeout: float, headed: bool = False
) -> int:
    directory = profile_dir(platform, profile)
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)  # live session cookies live here
    image: Path | None = None
    kwargs = get_launch_kwargs()
    # Headless is fine when the QR is read from a screenshot; --headed opens a
    # real window (WSLg on this machine) so a person can log in directly.
    kwargs["headless"] = not headed
    kwargs.setdefault("locale", "zh-CN")
    kwargs.setdefault("viewport", {"width": 1440, "height": 900})
    async with async_playwright() as playwright:
        context: BrowserContext = await playwright.chromium.launch_persistent_context(
            str(directory), **kwargs
        )
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(spec.login_url, wait_until="domcontentloaded", timeout=45_000)
            await page.wait_for_timeout(2_000)
            if await is_logged_in(page, platform, spec):
                print(f"  ✓ 这个 profile 已经登录过{spec.label}：{directory}")
                return 0
            image = await take_qr(page, platform, spec)
            print(f"  ✓ {spec.label}登录二维码：{image}")
            if headed:
                print("    浏览器窗口已打开，也可以直接在窗口里登录；扫码或登录成功会自动继续。")
            else:
                print("    用手机 App 扫码确认；过期会自动换一张。")
            if not await wait_for_scan(page, platform, spec, timeout):
                print(f"  ✗ 等待扫码超时（{timeout:.0f} 秒）", file=sys.stderr)
                return 1
            await page.goto(spec.home_url, wait_until="domcontentloaded", timeout=45_000)
            await page.wait_for_timeout(4_000)
            if not await is_logged_in(page, platform, spec):
                print(f"  ✗ 扫码后无法确认{spec.label}创作者中心登录状态", file=sys.stderr)
                return 1
            print(f"  ✓ {spec.label}已登录，会话保存在 {directory}")
            return 0
        finally:
            await context.close()
            if image is not None:
                image.unlink(missing_ok=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="browser_login.py", description="扫码登录一个平台的创作者后台")
    parser.add_argument("platform", choices=sorted(SPECS))
    parser.add_argument("--account-id", type=int, help="用平台里的账号 id 命名会话目录（acc_<id>）")
    parser.add_argument("--profile", default="main", help="不传 --account-id 时的会话名")
    parser.add_argument(
        "--timeout", type=float, default=300.0, help="等待扫码的秒数；0 = 一直等到扫码（二维码持续刷新）"
    )
    parser.add_argument("--headed", action="store_true", help="打开可见的浏览器窗口（WSLg），直接在窗口里登录")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    # This runs unattended in the background; without line buffering the QR
    # path sits in the buffer until the process exits.
    sys.stdout.reconfigure(line_buffering=True)
    args = parse_args(argv)
    try:
        return asyncio.run(
            run(
                args.platform,
                SPECS[args.platform],
                profile_name(args),
                args.timeout,
                args.headed,
            )
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"  ✗ 登录失败：{exc.__class__.__name__}: {str(exc)[:200]}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
