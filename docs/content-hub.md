# 素材管理中台 · 使用说明

> 一句话：**AI 生成 / 历史回填 → 统一素材库 → 先审后发 → 按个人账号分发并留痕**。
> 开源默认不配置任何内网/云服务或通知目标；先审核再分发。
> 本文的 legacy `approve` 是共享管理 `API_KEY` 下的状态迁移，不会验证调用者一定是人。Agent
> 自动化请使用 [Agent contract v1](agent-contract.md) 的独立 caller/human-approver 身份和摘要绑定；
> human token 仍须由外部权限/工作流隔离保管。

## 1. 底层逻辑（一张图）

在内容库的「个人文风档案」可使用代表作分析文风、对同一段新稿进行匿名试写，并从建议稿和人工定稿中挑选新的规则。[个人文风操作说明](personal-writing-voice.md)

在母稿详情保存定稿后，从「多媒介素材包」选择视频、播客或博客。每种媒介在同一定稿版本下只创建一份，保存在母稿所属项目，可以重新打开或下载 ZIP。版本变更后可创建新版。来源母稿、定稿版本、项目及配图对应关系记录在包内的 `manifest.json`，同时附带该版来源全文。

| 素材包 | 交付文件 |
| --- | --- |
| 视频 | 分镜与口播 Markdown、`video-brief.json` 和母稿已附的相关媒体；每段口播可使用项目配图或文字卡片制作 |
| 播客 | 可录制的分节文稿、`podcast-brief.json` 和母稿已附的音频或封面 |
| 博客 | 可编辑的 `post.md`，含标题 front matter、正文和项目配图 |

打开视频或播客素材包即可制作成品。视频画面可用母稿配图、上传的 PNG、JPEG、WebP、GIF、MP4、WebM 或本机生成的标题卡，可选片头淡入。配音可用读稿合成的中文语音或上传的 WAV、MP3。配乐可选本机生成的和弦，也可以上传自己的音轨。视频制作页同时保存投稿标题、简介、标签和 B 站分区。

点击「生成视频成片」或「生成播客音频」，即可在当前页播放成品。每组文稿、所选素材、投稿信息和效果会保存一份独立草稿。相同设置重试会打开已存成品。更新选择后可制作另一版。成品详情能返回制作素材包和来源母稿。「下载素材包」提供实际文件、制作记录和素材摘要。视频 ZIP 内的 `video.mp4`、`cover.jpg`、`pack.json` 可直接供仓库的 B 站打包脚本使用。[B 站投稿包脚本](../scripts/bili_pack.py)

本机制作需要 FFmpeg，可用 `uv sync --extra news-video` 安装项目提供的编码器。中文读稿使用 Windows 中文系统语音或 Linux 的 `espeak-ng`，上传配音也可完成制作。用标题卡时，Linux 需要安装 Noto CJK 字体或通过 `TECH_NEWS_FONT` 指定字体文件。单个成品的配音最长 30 分钟。视频使用 H.264 和 AAC，播客使用 MP3。

### Windows 本机带图送审和排程

让工作台和 worker 以同一 Windows 账户运行。在本机固定 NTFS 卷的现有父目录下，为 `AGENT_ASSET_VAULT_ROOT` 指定一个新的专用目录。默认值为 `data/agent-vault`。工作台第一次保存配图时会创建只允许该账户访问的目录和按内容摘要命名的文件。已有目录也会校验所有者、访问权限及实际路径。之前采用普通文件存储的配图可在母稿重新上传，并在平台稿「配图」中选用新图。Linux 和 WSL 继续使用原有 POSIX 素材库。

在平台稿选择账号与时间后送审。独立审核人能预览或下载本次的原始图片。批准并排程后，worker 会再次核对文件摘要和大小，并在发布器读取期间锁定临时副本。工作台生成的成品及上传的配图使用同一套校验。各账号可执行的操作以平台适配器的能力为准。[Windows 文件共享模式](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew) [Windows 文件重命名语义](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info) [平台能力矩阵](platform-capabilities.md)

```
AI 生成（短剧 / 播客 / 博客 / 图文）┐
                                   ├─→ 素材库(Article)  ──状态机──→ 分发(PublishJob, 每账号一条)
历史已发（导出文件回填 / 在线采集）  ┘   DRAFT  待审             ──→ worker(风控/限流/metrics) ──→ 平台
                                        READY  审过
                                        SCHEDULED 已分发
                                        PUBLISHING / PUBLISHED
```

- **素材** = `Article`（含文章/视频/博客/播客，content_type=IMAGE_TEXT/VIDEO/LONG_ARTICLE/AUDIO）+ `Asset`（视频/图片/音频文件）。
- **分发记录** = `PublishJob`（挂 `account_id` + platform + status + platform_url）——天然按**个人账号**留痕。
- **状态门槛**：legacy 内容先落 DRAFT，调用 `approve` 进入 READY 后才能 `distribute`；这条旧 API
  只校验管理 key。v1 另用不可变 plan、独立审批和幂等 schedule，不复用该身份语义。

## 2. 核心模块

| 模块 | 职责 |
|------|------|
| `content/distributor.py` | 入库 / 审核 / 分发 / 留痕 / 历史回填 |
| `content/collector.py` | 平台导出文件（CSV/JSON）→ 历史回填 |
| `pipeline/{script_to_drama,topic_to_podcast,topic_to_blog}.py` | 三场景生成 |
| `video/happyhorse.py` | 可选 HappyHorse 兼容协议文生视频适配器 |
| `scheduler/worker.py` | 消费 PublishJob 真发布（含风控闭环） |
| `api/main.py` `/ui/accounts/{id}` | 账号详情页（历史+新发记录可视化） |

## 3. 常用流程

### 3.1 生成即入库（待审）
```python
from ai_ops.content import distributor
from ai_ops.pipeline import ScriptToDramaPipeline
from ai_ops.pipeline.script_to_drama import DramaRequest
from ai_ops.core.schemas import VideoBrief
from ai_ops.core.enums import Platform

plan = await ScriptToDramaPipeline().plan(DramaRequest(
    brief=VideoBrief(theme="逆袭短剧", script="...", duration_seconds=10, resolution="1080x1920"),
    platforms=[Platform.DOUYIN, Platform.XIAOHONGSHU], title="逆袭短剧·第一集",
))
arts = distributor.stage_clip_plan(session, topic_id, plan, title="逆袭短剧·第一集")  # → DRAFT 待审
```
播客 `stage_podcast_result`、博客 `stage_blog_content` 同理。

### 3.2 审核 → 按账号分发
```python
distributor.approve(session, article_id)                       # DRAFT → READY
jobs = distributor.distribute(session, article_id,             # 仅 READY 可分发
                              account_ids=[1, 2])              # 省略则按 target_platforms 自动选号
# 每个账号一条 PublishJob(PENDING)；真发布由 scheduler.worker 拉起
```

### 3.3 历史发布回填（之前/手动发的也纳入管理）
```python
from ai_ops.content import collector
collector.import_from_csv(session, account_id, "抖音导出.csv")   # 列名容错：标题/作品链接/作品id/发布时间/类型
# 或 collector.import_from_json(session, account_id, "posts.json")
```
> 价值：① 按账号记录补全历史 ② **喂查重**（避免重复生成你发过的）③ 数据统计完整。幂等，可反复跑。

### 3.4 按账号查记录 / 看后台
```python
recs = distributor.list_account_jobs(session, account_id)      # 历史 + 新发
```
浏览器打开 `/ui/accounts/{account_id}` 看该号全貌。

## 4. HTTP 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/articles/{id}/approve` | 审核通过 DRAFT→READY |
| POST | `/articles/{id}/distribute` | 按账号分发（body=account_ids，可空=自动选号） |
| GET  | `/accounts/{id}/jobs` | 按账号查分发记录 |
| POST | `/accounts/{id}/import-published` | 批量回填历史发布 |
| GET  | `/ui/accounts/{id}` | 账号详情页 |

## 5. 视频引擎（短剧）配置

HappyHorse 是可选的兼容协议适配器。开源配置不附带端点或凭证；使用者必须填写自己有权访问的服务：

```dotenv
WUKONG_API_KEY=
WUKONG_VIDEO_JOBS_URL=
WUKONG_VIDEO_MODEL=happyhorse-1.0-t2v
```

LLM 默认使用公开 OpenAI 端点；也可配置你自己有权使用的 OpenAI 兼容网关。不要把 key 或私有端点提交到仓库。

## 6. 现状与边界

- 已有生成 / 历史回填 / 审核 / 按账号分发 / 留痕 / 后台可视化的代码与自动化测试。
- ⚠️ **真上传平台**（抖音等）需在能装 `social-auto-upload` + 账号 cookie 的机器上跑 worker；
  它们不是当前可用承诺；以 [平台能力矩阵](platform-capabilities.md) 为准。
- ⚠️ 播客 ListenHub 需自备 Free key（`LISTENHUB_API_KEY`）。
