"""微信公众号 Easel 会话版 Publisher — 薄壳 wrapper，复用 vendored Easel 扫码会话。

为什么需要：自建 ``WechatMpPublisher`` 走 persistent-context + 占位 selector，
尚未真发校准；而 vendored Easel（vendor/easel，Apache-2.0，上游 commit 见
``EASEL_UPSTREAM_COMMIT``）的 ``weixin_mp_stats.py`` 已端到端跑通「后台扫码会话」：
免 AppID/AppSecret、免 IP 白名单、未认证个人号可用，publish=建草稿、stats 真实读回。
本适配器只做翻译与失败语义治理，不重写发布核心逻辑（反爬/上传归属 Easel）。

阶段 1：仅「保存为草稿」——**绝不触发群发/freepublish**。与 WechatMpPublisher 同一
纪律：确认草稿=外部副作用但非公开发布，故 success=False/effect_applied=True/
retryable=False，Article 永不被误标 PUBLISHED，fallback 不会制造重复草稿。

默认关闭（``easel_wechat_publisher_enabled``），与其余 canary 一致；启用前须完成
专用账号 canary 与 readback 证据卡。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import shutil
import tempfile
from pathlib import Path

from ..agent_contract.schemas import MAX_STAGE_ASSETS
from ..config import settings
from ..core.enums import AccountHealth, AssetType, ContentType, Platform
from ..core.schemas import PublishContent, PublishResult
from ..runtime.subprocess import communicate_bounded, stop_process_group
from .wechat_evidence import BodyImages, receipt_id
from .base import AgentContractAssetRule, AgentContractRendererDescriptor, PublisherBase

# 版本门禁：锁定 vendored Easel 上游 commit，升级须重新审计并更新此常量。
EASEL_UPSTREAM_COMMIT = "011e10d"
EASEL_SCRIPT_REL = Path("vendor/easel/skills/shared/scripts/weixin_mp_stats.py")


def _repo_root() -> Path:
    # src/ai_ops/publishers/easel_wechat.py -> parents[3] = repo root
    return Path(__file__).resolve().parents[3]


def easel_script_path() -> Path:
    return _repo_root() / EASEL_SCRIPT_REL


async def run_easel_script(args: list[str], timeout: float = 120.0) -> tuple[int, str, str]:
    """执行 vendored Easel 脚本，返回 (returncode, stdout, stderr)。

    独立成模块级函数便于单测 monkeypatch（不真spawn浏览器/子进程）。
    """
    script = easel_script_path()
    if not script.is_file():
        return (127, "", f"easel script missing: {script}")
    command = (["-m", "ai_ops.publishers.easel_draft", *args[1:]]
               if args[0] == "publish" else [str(script), *args])
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=os.name == "posix",
    )
    try:
        out, err = await asyncio.wait_for(
            communicate_bounded(proc), timeout=timeout
        )
    except (asyncio.TimeoutError, asyncio.CancelledError) as error:
        await stop_process_group(proc)
        if isinstance(error, asyncio.CancelledError):
            raise
        return (-1, "", "timeout")
    return (proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))


def _parse_json(stdout: str) -> dict | None:
    try:
        data = json.loads(stdout.strip().splitlines()[-1])
        return data if isinstance(data, dict) else None
    except (ValueError, IndexError):
        return None


def _profile_args(credential):
    base = credential.get("easel_profile_base")
    return ["--profile-base", base] if isinstance(base, str) and base else []


def _matches_account(data, name):
    return isinstance(data.get("name"), str) and data["name"].strip() == name.strip()


class EaselWechatPublisher(PublisherBase):
    platform = Platform.WECHAT_MP
    kind = "easel_wechat_oa"  # namespaced 字符串，持久化 job 列为有界字符串
    supports_metrics = True

    agent_contract_renderer_descriptor = AgentContractRendererDescriptor(
        renderer_id="easel_wechat_oa_draft",
        contract_version="1",
        adapter_version=EASEL_UPSTREAM_COMMIT + "+verified-draft-1",
        platform=Platform.WECHAT_MP,
        publisher_kind="easel_wechat_oa",
        accepted_extra_keys=("digest",),
        accepts_tags=False,
        requires_external_account_id=False,
        asset_rules=(AgentContractAssetRule(asset_type=AssetType.IMAGE, min_count=1, max_count=MAX_STAGE_ASSETS),),
    )

    def render_agent_contract_payload(self, content: PublishContent) -> dict[str, object]:
        # 纯投影：不含凭证/宿主路径，供审批摘要与写前重算复用。
        return {
            "title": content.title,
            "body": content.body,
            "digest": str(content.extra.get("digest", "")),
            "cover_asset_count": len(content.images),
        }

    async def login(self, account_id: int, credential: dict) -> bool:
        return await self.health_check(account_id, credential) == AccountHealth.HEALTHY

    async def health_check(self, account_id: int, credential: dict) -> AccountHealth:
        rc, out, _ = await run_easel_script(["whoami", *_profile_args(credential)])
        data = _parse_json(out)
        if rc != 0 or data is None or data.get("error"):
            return AccountHealth.UNKNOWN
        if not data.get("loggedIn"):
            return AccountHealth.EXPIRED
        name = credential.get("easel_account_name")
        if name and (not isinstance(name, str) or not _matches_account(data, name)):
            return AccountHealth.UNKNOWN
        return AccountHealth.HEALTHY

    async def collect_metrics(self, post_id: str, post_url: str | None, credential: dict) -> dict:
        rc, out, _ = await run_easel_script(["stats", *_profile_args(credential)])
        data = _parse_json(out)
        if rc != 0 or data is None:
            raise NotImplementedError("Easel 发表数据无法读取")
        # 草稿（无公开 URL）没有公开阅读/点赞/评论数据：fail-closed 跳过，绝不伪造计数。
        # 已发表文章的逐篇 likes/comments 需上游 stats 扩展后才能归一化（Phase C），
        # 当前同样跳过而非用账号级数据冒充逐篇指标。
        return {"skipped": True}

    async def publish(
        self, account_id: int, credential: dict, content: PublishContent
    ) -> PublishResult:
        if content.content_type == ContentType.VIDEO:
            return PublishResult(success=False, retryable=False, error="公众号图文适配器不支持视频")
        if not (content.title or "").strip():
            return PublishResult(success=False, retryable=False, error="标题为空")
        if not content.images or not Path(content.images[0]).is_file():
            return PublishResult(success=False, retryable=False, error="公众号草稿需有效封面图")
        if not easel_script_path().is_file():
            return PublishResult(success=False, retryable=False, error="vendored Easel 脚本缺失")

        account = credential.get("easel_account_name")
        if not isinstance(account, str) or not account.strip():
            return PublishResult(success=False, retryable=False, error="请配置本账号的 Easel 公众号名称")
        profile_args = _profile_args(credential)
        rc, out, _ = await run_easel_script(["whoami", *profile_args])
        who = _parse_json(out)
        if rc != 0 or not (who and who.get("loggedIn")):
            return PublishResult(success=False, retryable=False, error="Easel 会话未登录，请先扫码")
        if not _matches_account(who, account):
            return PublishResult(success=False, retryable=False, error="Easel 会话中的公众号与目标账号不符")

        from .wechat_mp_api import _render_body_html

        html = _render_body_html(content.body or "")
        parsed = BodyImages(html)
        refs = content.approved_image_refs if content.exact_approval else []
        paths = dict(zip(refs, content.images))
        sources = list(dict.fromkeys(attrs.get("src") for _, _, attrs in parsed.tags))
        if (parsed.unsupported or parsed.wiki_image or any(src not in paths for src in sources)
                or (refs and len(refs) != len(content.images))):
            return PublishResult(success=False, retryable=False, error="请将公众号正文配图与稿件一起导入")

        digest = str(content.extra.get("digest") or (content.body or "")[:100])
        with tempfile.TemporaryDirectory(prefix="wechat-draft-") as directory:
            root = Path(directory)
            html_path = root / "draft.html"
            cover = Path(content.images[0])
            try:
                names = {}
                for index, src in enumerate(sources, 1):
                    source = Path(paths[src])
                    name = f"body-{index:02d}{source.suffix.lower()}"
                    shutil.copyfile(source, root / name)
                    names[src] = name
                cover_dest = root / ("cover" + cover.suffix.lower())
                shutil.copyfile(cover, cover_dest)
                html_path.write_text(parsed.with_uploaded_images(names), encoding="utf-8")
            except OSError:
                return PublishResult(success=False, retryable=False, error="公众号配图无法读取")

            _, out, _ = await run_easel_script(
                ["publish", "--html", str(html_path), "--cover", str(cover_dest),
                 "--title", content.title, "--digest", digest,
                 "--expected-images", str(len(parsed.tags)), "--account", account, *profile_args],
                timeout=settings.wechat_mp_api_timeout_seconds,
            )
        return draft_result(_parse_json(out), len(parsed.tags))


def draft_result(data, expected):
    data = data or {}
    stage = data.get("stage")
    media_id = receipt_id(data.get("media_id"))
    counts = {key: data[key] for key in
              ("images_expected", "images_uploaded", "assets_expected", "images_read_back", "failed_asset")
              if type(data.get(key)) is int}
    content_flags = {key: data[key] for key in ("body_match", "image_match", "title_match", "digest_match", "cover_match")
                     if type(data.get(key)) is bool}
    if stage in {"preflight_failed", "cover_upload_failed", "inline_upload_failed", "invalid_delivery_html",
                 "session_unavailable", "account_mismatch", "draft_rejected"}:
        return PublishResult(
            success=False, retryable=False, error=f"公众号草稿未创建（{stage}）",
            raw_response={"stage": stage, "write_started": False, **counts},
        )
    if media_id and media_id.isdigit():
        verified = (stage == "draft_verified"
                    and all(counts.get(key) == expected for key in ("images_expected", "images_read_back"))
                    and counts.get("images_uploaded") == counts.get("assets_expected")
                    and type(counts.get("images_uploaded")) is int
                    and (1 if expected else 0) <= counts["images_uploaded"] <= expected
                    and len(content_flags) == 5 and all(content_flags.values()))
        return PublishResult(
            success=False, effect_applied=True, retryable=False, platform_post_id=media_id,
            error=("公众号草稿已回读验收，待人工发表" if verified else "草稿已创建但回读不符，请核对原草稿"),
            raw_response={"stage": "draft_only" if verified else "draft_readback_failed",
                          "write_started": True, **counts, **content_flags},
        )
    return PublishResult(
        success=False, retryable=False, outcome_uncertain=True,
        error="Easel 草稿提交状态无法确认，请到公众号后台核验",
        raw_response={"stage": "draft_save_unknown", "write_started": True, **counts},
    )
