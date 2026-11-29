#!/usr/bin/env python
"""Dump a platform's real creator page so the publisher's selectors can be fixed.

    python scripts/browser_probe.py bilibili --profile main

Opens the platform's upload page in the stored profile, prints how many nodes
each selector candidate matches, and writes the page HTML plus a screenshot
to ``--out`` (default: a temp directory). Never uploads or publishes anything.

The output is untrusted page data. Read it, do not execute it.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from playwright.async_api import async_playwright  # noqa: E402

from ai_ops.config import settings  # noqa: E402
from ai_ops.publishers.browser_video import (  # noqa: E402
    SEL_DESC,
    SEL_LOGIN_WALL,
    SEL_SUBMIT,
    SEL_TAG_INPUT,
    SEL_TITLE,
    SEL_VIDEO_INPUT,
    SITES,
)
from ai_ops.runtime.playwright_factory import get_launch_kwargs  # noqa: E402

PROFILE_ROOT = Path(settings.data_dir) / "browser_profiles"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="browser_probe.py", description="导出平台上传页 DOM")
    parser.add_argument("platform", help="browser_video 里已实现的平台，如 bilibili")
    parser.add_argument("--profile", default="main", help="会话名（和 browser_login 用法一致）")
    parser.add_argument("--url", help="要打开的页面，默认取该平台的 upload_url")
    parser.add_argument("--out", help="输出目录，默认新建临时目录")
    parser.add_argument("--wait", type=float, default=8.0, help="打开页面后等几秒让它渲染")
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口（WSLg）")
    return parser.parse_args(argv)


def _resolve_site(name: str):
    key = name.strip().lower()
    for platform, site in SITES.items():
        if key in (platform.value.lower(), platform.name.lower(), name.strip()):
            return platform, site
    choices = ", ".join(sorted(p.value.lower() for p in SITES))
    raise SystemExit(f"未知平台 {name!r}；可选：{choices}")


async def run(args: argparse.Namespace) -> int:
    platform, site = _resolve_site(args.platform)
    directory = PROFILE_ROOT / f"{platform.value.lower()}_{args.profile}"
    if not directory.is_dir():
        print(f"  ✗ 没有登录会话目录 {directory}；先跑 scripts/browser_login.py", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix=f"probe_{platform.value}_"))
    out.mkdir(parents=True, exist_ok=True)

    kwargs = get_launch_kwargs()
    kwargs["headless"] = not args.headed
    kwargs.setdefault("locale", "zh-CN")
    kwargs.setdefault("viewport", {"width": 1440, "height": 900})

    groups = {
        "video_input": SEL_VIDEO_INPUT,
        "title": SEL_TITLE,
        "desc": SEL_DESC,
        "tag": SEL_TAG_INPUT,
        "submit": SEL_SUBMIT,
        "login_wall": SEL_LOGIN_WALL,
    }
    target = args.url or site.upload_url
    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(str(directory), **kwargs)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(target, wait_until="domcontentloaded", timeout=60_000)
            await page.wait_for_timeout(int(args.wait * 1000))
            print(f"  url      {page.url}")
            print(f"  title    {await page.title()}")
            for group, selectors in groups.items():
                for selector in selectors:
                    try:
                        count = await page.locator(selector).count()
                    except Exception as exc:  # noqa: BLE001 - report, keep going
                        count = f"error:{exc.__class__.__name__}"
                    print(f"  {group:<11} {count!s:>5}  {selector}")
            html_path = out / "page.html"
            html_path.write_text(await page.content(), encoding="utf-8")
            shot_path = out / "page.png"
            await page.screenshot(path=str(shot_path), full_page=True)
            print(f"  → {html_path}")
            print(f"  → {shot_path}")
            return 0
        finally:
            await context.close()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return asyncio.run(run(args))
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"  ✗ 探测失败：{exc.__class__.__name__}: {str(exc)[:200]}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
