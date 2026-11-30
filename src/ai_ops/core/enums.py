from enum import Enum


class Platform(str, Enum):
    XIAOHONGSHU = "xiaohongshu"
    DOUYIN = "douyin"
    ZHIHU = "zhihu"
    TOUTIAO = "toutiao"
    BILIBILI = "bilibili"
    KUAISHOU = "kuaishou"
    WECHAT_VIDEO = "wechat_video"
    WECHAT_MP = "wechat_mp"  # 微信公众号图文
    BAIJIAHAO = "baijiahao"
    SOHUHAO = "sohuhao"  # 搜狐号（门户系媒体）
    TIKTOK = "tiktok"
    YOUTUBE = "youtube"
    GITHUB_PAGES = "github_pages"  # 自有博客（Hexo / Jekyll / Hugo / 纯静态）


class ContentType(str, Enum):
    IMAGE_TEXT = "image_text"
    VIDEO = "video"
    LONG_ARTICLE = "long_article"
    AUDIO = "audio"  # AI 播客等音频内容


class ArticleStatus(str, Enum):
    DRAFT = "draft"
    READY = "ready"
    SCHEDULED = "scheduled"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    FAILED = "failed"
    DEAD = "dead"


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    RETRYING = "retrying"
    DEAD = "dead"


class MetricsTaskStatus(str, Enum):
    """Durable lifecycle for one post-publication metrics window."""

    QUEUED = "queued"
    CLAIMED = "claimed"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class AssetType(str, Enum):
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLE = "subtitle"
    DOCUMENT = "document"  # 简历 PDF/Word 等文档（jobhunt 专题）


class AssetSource(str, Enum):
    USER_UPLOAD = "user_upload"
    AI_GENERATED = "ai_generated"
    STOCK_LIBRARY = "stock_library"
    EXTERNAL_TOOL = "external_tool"


class AccountHealth(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    BANNED = "banned"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


class PublisherKind(str, Enum):
    """发布器实现类型，决定底层调用哪个外部工具。"""

    SOCIAL_AUTO_UPLOAD = "social_auto_upload"
    ZHIHU_CLI = "zhihu_cli"
    YOUTUBE_UPLOADER = "youtube_uploader"
    BILITOOL = "bilitool"  # B站 bilitool CLI（默认关闭 canary）
    WECHAT_MP_API = "wechat_mp_api"  # 公众号官方草稿/发布 API（默认关闭 canary）
    DOUYIN_OPEN_API = "douyin_open_api"  # 抖音开放平台官方视频发布 API（默认关闭 canary）
    KUAISHOU_OPEN_API = "kuaishou_open_api"  # 快手开放平台官方视频发布 API（默认关闭 canary）
    BROWSER_RPA = "browser_rpa"  # 驱动已登录的真实浏览器操作创作者后台（默认关闭）
    XHS_TOOLKIT = "xhs_toolkit"
    XHS_AI_PUBLISHER = "xhs_ai_publisher"
    SHORT_VIDEO_AUTO = "short_video_auto"
    HEXO = "hexo"
    JEKYLL = "jekyll"
    HUGO = "hugo"


class VideoEngineKind(str, Enum):
    MONEY_PRINTER_TURBO = "money_printer_turbo"
    NARRATO_AI = "narrato_ai"
    FFMPEG_RAW = "ffmpeg_raw"
    KLING = "kling"  # 可灵（快手）云视频生成，AI 短剧主力，本地零算力


class PodcastProviderKind(str, Enum):
    """AI 播客生成提供方类型（云 API，本地零算力）。"""

    LISTENHUB = "listenhub"  # ListenHub / Marswave 云播客 API


class VideoClipperKind(str, Enum):
    """视频剪辑器实现类型 —— 与 VideoEngineKind（生成）正交：
    Engine = 从 brief 造视频；Clipper = 从已有长视频切短片段。
    """

    FUNCLIP = "funclip"
