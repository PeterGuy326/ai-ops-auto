#!/usr/bin/env python
"""Fill a prepared video package's upload form, and optionally really publish it.

    # 1) 只填表、截图，不提交（平台选择器验收用）
    python scripts/browser_canary.py bilibili --pack "/mnt/c/.../B站-自动投稿为什么失效" \
        --declaration "内容无需标注" --category-parent "科技数码"

    # 2) 真实发布 — 公开且不可撤销，只在看过截图后使用
    python scripts/browser_canary.py bilibili --pack "..." --submit

The pack folder must hold ``content.json`` (title/desc/tags[/tid_name]) and the
video named in it or ``video.mp4``; a cover image is required where the site
requires one (Bilibili). A report JSON is written next to the pack under
``_canary/``. The only success signal is the publisher's receipt id.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from ai_ops.core.enums import ContentType, Platform  # noqa: E402
from ai_ops.core.schemas import PublishContent  # noqa: E402
from ai_ops.publishers.browser_video import SITES, BrowserVideoPublisher  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="browser_canary.py", description="用真实账号跑一次视频投稿")
    parser.add_argument("platform", help="已实现的平台，如 bilibili")
    parser.add_argument("--pack", required=True, help="素材目录（content.json + 视频）")
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile", help="browser_login.py 用的会话名（默认 main）")
    profile.add_argument("--account-id", type=int, help="使用 browser_login.py --account-id 的会话")
    parser.add_argument("--submit", action="store_true", help="真的点投稿（默认只填表）")
    parser.add_argument("--evidence", help="截图/报告目录，默认 <pack>/_canary")
    parser.add_argument(
        "--declaration",
        help="创作声明原文（如 内容无需标注）；也可写在 content.json 的 declaration",
    )
    parser.add_argument(
        "--category-parent",
        help="分区页只列出一级分区时先点它（如 科技数码）；也可写在 content.json",
    )
    return parser.parse_args(argv)


def _site(name: str):
    key = name.strip().lower()
    for platform, site in SITES.items():
        if key in (platform.value.lower(), platform.name.lower()):
            return platform, site
    choices = ", ".join(sorted(p.value.lower() for p in SITES))
    raise SystemExit(f"未知平台 {name!r}；可选：{choices}")


def load_pack(pack: Path) -> PublishContent:
    manifest_path = pack / "content.json"
    if not manifest_path.is_file():
        raise SystemExit(f"缺少 {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    video_name = manifest.get("video") or "video.mp4"
    video = pack / video_name
    if not video.is_file():
        raise SystemExit(f"缺少视频 {video}")
    cover_name = manifest.get("cover") or "cover.jpg"
    cover = pack / cover_name
    extra: dict = {}
    if cover.is_file():
        extra["cover"] = str(cover)
    if manifest.get("tid_name"):
        extra["tid_name"] = manifest["tid_name"]
    if manifest.get("category"):
        extra["category"] = manifest["category"]
    if manifest.get("declaration"):
        extra["declaration"] = manifest["declaration"]
    if manifest.get("category_parent"):
        extra["category_parent"] = manifest["category_parent"]
    return PublishContent(
        title=str(manifest.get("title") or "").strip(),
        body=str(manifest.get("desc") or "").strip(),
        content_type=ContentType.VIDEO,
        videos=[str(video)],
        tags=list(manifest.get("tags") or [])[:10],
        extra=extra,
    )


async def run(args: argparse.Namespace) -> int:
    platform, site = _site(args.platform)
    pack = Path(args.pack)
    content = load_pack(pack)
    if args.declaration:
        content.extra["declaration"] = args.declaration
    if args.category_parent:
        content.extra["category_parent"] = args.category_parent
    evidence = Path(args.evidence) if args.evidence else pack / "_canary"
    publisher = BrowserVideoPublisher(platform)
    account_id = args.account_id if args.account_id is not None else 0
    credential = {"profile": args.profile or "main"} if args.account_id is None else {}

    print(f"  平台  {site.label}（{platform.value}）")
    print(f"  标题  {content.title}")
    print(f"  视频  {content.videos[0]}")
    print(f"  模式  {'真实投稿' if args.submit else '只填表，不提交'}")
    if args.submit:
        result = await publisher.publish(account_id, credential, content)
    else:
        result = await publisher.prepare(account_id, credential, content, evidence)

    evidence.mkdir(parents=True, exist_ok=True)
    report = {
        "platform": platform.value,
        "mode": "submit" if args.submit else "prepare",
        "success": result.success,
        "effect_applied": result.effect_applied,
        "retryable": result.retryable,
        "outcome_uncertain": result.outcome_uncertain,
        "platform_post_id": result.platform_post_id,
        "platform_url": result.platform_url,
        "error": result.error,
        "raw_response": result.raw_response,
    }
    report_path = evidence / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  → {report_path}")

    if result.success:
        label = "投稿已受理，请在创作者中心核对审核及可见性" if platform == Platform.DOUYIN else "已发布"
        print(f"  ✓ {label}  {result.platform_post_id}  {result.platform_url}")
        return 0
    if not args.submit:
        steps = (result.raw_response or {}).get("steps") or {}
        print(f"  表单步骤  {json.dumps(steps, ensure_ascii=False)}")
        print(f"  结果      {result.error}")
        return 0 if (result.raw_response or {}).get("prepared") else 1
    print(f"  ✗ {result.error}")
    if result.outcome_uncertain:
        print("  ⚠ 结果不确定：不要重试，先到平台后台核对有没有这条稿件。")
    return 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return asyncio.run(run(args))
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"  ✗ 运行失败：{exc.__class__.__name__}: {str(exc)[:300]}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
