"""素材库 — 手机照片 / 视频 0 步入库。

当前唯一来源是百度网盘（手机端「相册自动备份」→ 开放平台 API）。
契约定死：只读（列目录 + 下载），任何删除 / 移动 / 上传接口都不在这里。

模块切分：
- baidu_pan.py：开放平台的 HTTP 层（设备码授权、列表、dlink、断点下载），纯函数 + 可注入 transport
- state.py：本地状态（已见 fs_id、目录游标）
- sync.py：一次同步的业务编排（按目录拉增量 → 下载 → 登记）
- cli_commands.py：typer 子组 `ai-ops materials ...`

SOP：docs/topics/百度网盘素材同步-SOP.md
"""

__all__ = ["baidu_pan", "state", "sync"]
