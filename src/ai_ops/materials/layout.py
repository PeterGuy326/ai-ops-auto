"""「干净空间」的目录布局：网盘侧 + 本地侧。

一条原则：**网盘是只进不出的采集端，本地是人的工作台。**

```text
百度网盘（你的账号）                       本地 data/materials/（gitignore）
/ai-ops-auto/            ← 素材总目录         ┌─ inbox/      网盘同步进来的原始素材（只增不改）
├── inbox/               ← 平台只读这里      ├─ workspace/  整理、打标、剪好的成片
│   └── photos/          ← 手机相册备份进这里 ├─ archive/    出过片的原片，保留但不扫
│   └── videos/                              └─ _staging/ _quarantine/ .state/
├── workspace/           ← 本地成片的网盘备份（只写，不扫）
└── archive/             ← 长期归档（只写，不扫）
```

为什么两侧都要有三层，而不是「网盘有、本地无所谓」：

1. 网盘那三层是**给人看的**——你在手机上翻素材时，一眼知道哪份是原片、哪份是成片。
2. 本地那三层是**给代码看的**——同步只往 `inbox/` 落，剪辑只读 `inbox/`、只写 `workspace/`。
   网盘同步**永远不会**污染你手动放进去的剪辑草稿。

本模块只做**路径计算**和**建目录**，不做网络请求；建网盘目录由 CLI 用 `create_folder` 调。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .sync import ARCHIVE, INBOX, WORKSPACE

# 网盘侧：平台只扫 inbox 下面的两个子目录。
PAN_PHOTOS = "photos"
PAN_VIDEOS = "videos"
PAN_SYNC_SUBDIRS = (PAN_PHOTOS, PAN_VIDEOS)
# 网盘侧：本地成片 / 归档的上传目标（本期只建不写，留给 vlog 剪辑那条线）。
PAN_OUTPUT_SUBDIRS = (WORKSPACE, ARCHIVE)


@dataclass(frozen=True)
class Layout:
    pan_root: str = "/ai-ops-auto"
    local_root: Path = Path("./data/materials")

    # ---------- 网盘侧 ----------

    @property
    def pan_sync_dirs(self) -> list[str]:
        """平台只读这几个目录。加目录 = 改这里 + 改 .env 的 BAIDU_PAN_SOURCE_DIRS。"""

        return [f"{self.pan_root}/{INBOX}/{sub}" for sub in PAN_SYNC_SUBDIRS]

    @property
    def pan_dirs_to_create(self) -> list[str]:
        return [
            self.pan_root,
            f"{self.pan_root}/{INBOX}",
            *(f"{self.pan_root}/{INBOX}/{sub}" for sub in PAN_SYNC_SUBDIRS),
            *(f"{self.pan_root}/{sub}" for sub in PAN_OUTPUT_SUBDIRS),
        ]

    # ---------- 本地侧 ----------

    @property
    def inbox(self) -> Path:
        return self.local_root / INBOX

    @property
    def workspace(self) -> Path:
        return self.local_root / WORKSPACE

    @property
    def archive(self) -> Path:
        return self.local_root / ARCHIVE

    def local_dirs(self) -> list[Path]:
        return [self.inbox, self.workspace, self.archive]

    def ensure_local(self) -> list[Path]:
        """建本地目录（幂等），返回**新建**的那些。"""

        created: list[Path] = []
        for directory in self.local_dirs():
            if not directory.exists():
                directory.mkdir(parents=True, exist_ok=True)
                created.append(directory)
        return created

    def describe(self) -> str:
        return (
            f"网盘：{self.pan_root}  （平台只读 inbox/{'/'.join(PAN_SYNC_SUBDIRS)}）\n"
            f"本地：{self.local_root.resolve()}  （inbox 只增 / workspace 剪稿 / archive 归档）"
        )
