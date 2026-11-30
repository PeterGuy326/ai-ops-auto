"""Describe the first login adapter actually selected for each news channel."""

from ..config import settings
from ..core.enums import Platform
from ..publishers.registry import default_registry, PublisherPluginResolutionError
from ..publishers.social_auto_upload import SAU_CLI_PLATFORM_MAP, SocialAutoUploadPublisher
from ..publishers.wechat_mp import WechatMpPublisher
from ..publishers.zhihu import ZhihuPublisher


def login_options():
    result = {}
    for platform in (
        Platform.XIAOHONGSHU,
        Platform.WECHAT_MP,
        Platform.ZHIHU,
        Platform.WECHAT_VIDEO,
    ):
        try:
            publishers = default_registry.resolve(platform)
        except PublisherPluginResolutionError:
            publishers = []
        primary = publishers[0] if publishers else None
        if isinstance(primary, SocialAutoUploadPublisher):
            interactive = (
                platform in SAU_CLI_PLATFORM_MAP
                and (settings.external_sau_path / "sau_cli.py").is_file()
            )
            method = "browser" if interactive else "official"
        elif isinstance(primary, (WechatMpPublisher, ZhihuPublisher)):
            method = "browser"
        else:
            # A configured plugin or API may validate existing credentials without an interactive login.
            method = "configured" if primary else "official"
        result[platform.value] = {
            "method": method,
            "metrics": bool(primary and primary.supports_metrics),
        }
    return result
