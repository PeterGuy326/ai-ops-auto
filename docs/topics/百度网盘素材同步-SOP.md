# 百度网盘素材同步 SOP（Alpha）

> 目标：手机拍的**照片 / 视频**以 **0 步**进入平台素材库，再由平台自动剪辑出 vlog。
> 本页是平台侧契约与边界说明。**接口路径、参数、字段、错误码均引自百度网盘开放平台官方文档
> （文档更新日期见各节标注）**；凡是文档里没写的（例如上传后索引延迟、跨账号拷贝的真实耗时），
> 一律标为「待实测」，不写成结论。
>
> 合规边界见 [§7](#7-合规与受限事项)；素材归属与版权见 `docs/anti-risk.md`；
> vlog 成片流程见 [`篮球vlog-sop.md`](篮球vlog-sop.md)；发布见 `docs/publishing-sop.md`。

## 1. 为什么是网盘，不是自己写 App

手机端最难的从来不是「拍」，是**后台稳定上传**。相册直传要自己做 iOS 后台任务、断点续传、
限流退避——而这套东西百度网盘手机端**已经在跑**，作者早就开着「相册自动备份」。

```
手机拍照 / 录视频
   │  百度网盘 App「相册自动备份」（手机端已有，0 步，不用我们写）
   ▼
百度网盘（官方开放平台 API，OAuth 2.0）
   │  平台定时拉新增（只拉 fs_id 没见过的新文件）
   ▼
素材库 data/materials/（本地，gitignore）
   │  ffmpeg 剪辑
   ▼
vlog 成片 → 发布流水线（publishing-sop.md）
```

**结论**：

- iOS 采集 App（#30）里「相册 0 步同步」这一项**不必自己写**，改成读网盘（见 §8）。
- 平台侧只做三件事：**授权、增量列表、下载**。没有上传、没有删除。
- 0 步是**手机端**的 0 步；平台侧需要一次性配置（§3），之后无人值守。

## 2. 事实边界：API 能做什么、不能做什么

所有接口共同要求：`User-Agent: pan.baidu.com`（漏了这个会被防盗链拦，errno `31326`）。

### 2.1 文件列表（增量发现）

| 用途 | 接口 | 关键参数 | 关键返回字段 |
|---|---|---|---|
| 图片列表 | `GET https://pan.baidu.com/rest/2.0/xpan/file?method=imagelist` | `parent_path`、`page`、`num`(默认 1000)、`order`(time/name/size)、`desc`、`recursion`、`web` | `info[].fs_id`、`path`、`server_filename`、`size`、`local_ctime`、`local_mtime`、`server_ctime`、`server_mtime`、`thumbs`（仅 `web=1`） |
| 视频列表 | `GET https://pan.baidu.com/rest/2.0/xpan/file?method=videolist` | 同上；默认 `order=name`、`desc=0` | 同上；`category` 固定为 `1`，有 `has_more` / `cursor` |
| 按上传时间取图片 | `GET https://pan.baidu.com/rest/2.0/xpan/multimedia?method=recentlist` | `category=3`(必填)、`start`、`limit`(≤1000；`resolution=on` 时 ≤100)、`stime` / `etime`(时间戳)、`sortby`、`order` | `list[].fs_id`、`filename`、`parent_path`、`server_ctime`(**上传时间**)、`size`、`width`、`height`、`thumbs`；`has_more` / `cursor` |

**两个必须知道的限制**（官方文档明确写的）：

1. **`imagelist` 没有时间范围过滤参数**——只有 `page` + `num` 分页，指定 `page` 时按修改时间倒序。
   所以「拉新增」只能靠**本地记住已见过的 `fs_id`**，不能靠 `stime` 增量。
2. **`imagelist` / `videolist` 的条目里没有 EXIF 拍摄时间、GPS、宽高、时长**。时间只有
   `local_ctime/mtime`（客户端记录的创建/修改时间）和 `server_ctime/mtime`（服务端时间）。
   真实拍摄时间和地点要在**下载后本地读**（`ffprobe` / EXIF）。

`recentlist` 是唯一带 `stime/etime` 的接口，但它**只覆盖图片**（`category=3`），没有对应的
「按上传时间取视频」。视频增量仍走 `videolist` + `fs_id` 比对。

### 2.2 下载

三阶段串行（官方文档原文结构）：

1. 列表接口拿 `fs_id`（和 `path`）。
2. `GET https://pan.baidu.com/rest/2.0/xpan/file?method=download&check_blue=1&esl=1`
   传 `app_id`、`user_id`(UID)、`path`，返回 `dlink`。（文档说明 `dlink` 由「查询文件信息」以
   `dlink=1` 获取；本节记录文档给出的 `method=download` 形态，落地前以实测为准。）
3. `GET <dlink>&access_token=<ACCESS_TOKEN>`，必须带 `User-Agent: pan.baidu.com`；
   可能先 302，需跟随跳转并保留鉴权参数。

| 限制 | 值 | 我们的处理 |
|---|---|---|
| `dlink` 有效期 | **8 小时** | 不缓存链接，下载前现取；errno `31360` 重新取 |
| 浏览器直下 | **不允许超过 50 MB** | 一律走程序下载，不用浏览器 |
| 大文件 | SDK 示例「仅支持小文件」，需自己加分片/断点 | 手机视频基本都超 50 MB：**按 `Range` 断点续传**（见 §5） |
| 目录权限 | 第三方应用默认只有 `/apps/{应用名}` 一个目录 | 见 §3 第 4 步：让用户在授权时追加相册目录 |

常见错误码：`20011` 路径不在允许范围 / 无接口权限、`20012` 超频率、`20013` 无接口权限、
`31045` access_token 失效、`31326` 防盗链（UA 不对）、`31360` 链接过期、`31362` 签名被截断。

### 2.3 用户身份

`user_id` 是下载接口的必填项。`GET https://pan.baidu.com/rest/2.0/xpan/device?method=iotqueryuinfo&device_id=...`
返回的是 **SVIP / IoT SVIP 状态与有效期**（`data.has_privilege`、`is_svip`、`end_time`），
**不含 UID**。`user_id`（UID）的获取路径官方文档里另有接口，落地前先确认并写入 §3 配置。

## 2.5 「干净空间」目录布局（`/ai-ops-auto`）

不自己盖车库，只在网盘里划一块地，**平台只读这一块**：

```text
百度网盘（/ai-ops-auto）                     本地 data/materials/
/ai-ops-auto/                                ├── inbox/       ← 平台唯一的落点（只增不改）
├── inbox/          ← 手机相册备份进这里      │   └── 2023-11/0000000011/a.jpg
│   ├── photos/     ← 平台只读                ├── workspace/   ← 整理、打标、剪好的成片
│   └── videos/     ← 平台只读                ├── archive/     ← 出过片的原片（保留不扫）
├── workspace/      ← 本地成片回传（只写）    ├── _staging/    ← 下载中的 .part
└── archive/        ← 长期归档（只写）        ├── _quarantine/ ← 大小对不上的
                                              └── .state/      ← fs_id / token（0600）
```

**三道硬约束**（都在代码里，不靠人记）：

1. `SyncConfig` 拒绝 `/ai-ops-auto` 以外的同步目录——写错成 `/DCIM` 或 `/` 会直接 ValueError，
   不会悄悄把整个网盘拉下来。
2. 同步只写 `inbox/`；`workspace/`（剪辑草稿）和 `archive/` 永远不会被同步碰。
3. `BaiduPanClient` 的写能力只有 `create_folder` 一个，且只建空目录；有测试钉死写方法集合。

**一次性建目录**：

```bash
BAIDU_PAN_APP_KEY=... BAIDU_PAN_SECRET_KEY=... ai-ops materials auth   # 先授权
ai-ops materials init-dirs                                            # 网盘 6 个 + 本地 3 个
```

`init-dirs` 自顶向下建（create 要求父目录已存在），重复执行安全（`rtype=1`，已存在返回 -8 视为成功）。
只想先建本地：`init-dirs --local-only`。

**在网盘 App 里要你手动做的一步**：把手机「相册自动备份」的目标设成 `/ai-ops-auto/inbox/photos`
（照片）和 `/ai-ops-auto/inbox/videos`（视频）。这一步是手机端的事，API 做不了。

## 3. 一次性配置（只有作者能做，做完就再也不碰）

前置：百度账号完成实名认证（个人/企业均可）、在[控制台](https://pan.baidu.com/union/console/applist)
创建应用，拿到 **AppKey**（`client_id`）和 **SecretKey**（`client_secret`）。

### 3.1 授权：必须用「目录授权模式」（设备码模式读不到 `/ai-ops-auto`）

**这一条是硬约束，不是偏好**：

1. 官方「创建应用」页写明：**2026-06-03 后创建的应用**，`method=download` 等接口
   **仅支持访问 `/apps/{应用名}` 目录下的文件**。
2. 要读 `/ai-ops-auto` 这种网盘根目录下的文件夹，必须走「目录授权」：
   授权链接带 `show_dir=1`，用户在授权页**手动勾选**该目录，平台返回 `authorized_paths`。
3. **设备码模式没有选目录的界面**，所以授权后读 `/ai-ops-auto` 照样 `20011`。

#### 创建应用时怎么填

| 字段 | 填什么 | 为什么 |
|---|---|---|
| 应用用途 | **个人使用** | 免审核、最多 10 用户，自用足够 |
| 应用类别 | 软件 | — |
| 应用分类 | 工具效率 | — |
| 应用名称 | 纯中文，如 **自媒体素材助手** | 控制台只收中文和数字；会出现在授权页和 `/我的应用数据/{名字}` |
| 应用描述 | ≥30 字且无标点 | 例：`用于个人自媒体工作流自动同步手机拍摄的照片和视频素材按拍摄日期整理并剪辑生成竖屏vlog成片` |

#### 授权流程（CLI 自动做）

```text
① ai-ops materials auth
   打印授权链接：
   https://pan.baidu.com/union/oauth/authorize
        ?response_type=code&client_id=<AppKey>
        &scope=basic,netdisk&show_dir=1

② 浏览器打开 → 选「指定目录授权」→ 勾选 /ai-ops-auto → 确认
   （不要选全盘授权：最小权限，平台只读这一个目录）
   浏览器跳到回调地址，地址栏带 ?code=xxx

③ ai-ops materials auth --code "<粘贴地址栏 URL 或纯 code>"
   GET https://pan.baidu.com/xpan/oauth/get?method=token
       &client_id=...&client_secret=...&code=...
   返回：access_token, refresh_token, expires_in, scope, authorized_paths
```

**回调地址注意**（官方 FAQ Q14）：**不能填 localhost / 127.0.0.1，必须是公网地址**。
所以 CLI 默认不传 `redirect_uri`，用平台默认回调地址，让你把地址栏 URL 贴回来即可，
不需要自己搭公网服务器。如果确有公网地址，写进 `BAIDU_PAN_REDIRECT_URI`。

**code 一次有效、10 分钟过期**；`authorized_paths` 必须保存，每次请求前校验目标路径在其中。

#### 刷新（每次运行都做）

```text
GET https://pan.baidu.com/xpan/oauth/get?method=refresh_token
    &client_id=...&client_secret=...&refresh_token=<上一次的>
返回新的 access_token / refresh_token；authorized_paths 继承不变
```

**`refresh_token` 单次有效**：刷新成功后**必须先落盘覆盖旧值，再使用新 token**。
并发刷新会互相作废，所以刷新要串行。access_token 默认 30 天有效，
不要拿 `expires_in` 当刷新周期；应在收到 `31045` 或快过期时刷一次。

### 3.2 目录授权（关键一步，否则永远 `20011`）

第三方应用默认只拥有 `/apps/{应用名}`（用户侧显示为 `/我的应用数据/{应用名}`）。
**手机相册自动备份进的是用户自己的相册目录**，默认在权限外。

所以要在授权流程里**追加目录授权**（官方文档「目录授权」）：让用户把「相机胶卷 / 相册备份」
文件夹加进授权范围。目录授权按「用户 × 应用」生效，不跨应用、不跨用户。

**落地前必做的一次确认**：拿一个真实账号，授权 `recentlist` / `imagelist`，
看能不能列到相册目录；列不到就说明目录授权没生效——这一步不通，后面全部不成立。

### 3.3 凭证落地

```dotenv
# .env（只本机，绝不提交）
BAIDU_PAN_APP_KEY=
BAIDU_PAN_SECRET_KEY=
# refresh_token 不在 .env：授权后写 data/materials/.state/baidu_pan.token.json（0600）
BAIDU_PAN_UID=                # 下载接口的 user_id，取值方式见 §2.3
BAIDU_PAN_APP_NAME=           # /apps/ 下的应用目录名
BAIDU_PAN_SOURCE_DIRS=        # 要同步的相册目录白名单，逗号分隔，以 / 开头
```

`refresh_token` 等同于账号会话，和 `HANDOFF-视频发布-RPA.md` 里登录态的处理纪律一致：
**不提交、不复制外发、不打包**；`.env.example` 只放占位符。

### 3.4 配额（决定定时策略，先看清再排期）

| 应用状态 | 频率 | 最大用户数 |
|---|---|---|
| **未上线审核（自己用就是这一档）** | **10 次 / 每小时** | 10 |
| 已通过上线审核 | 按需分配（白名单制） | 不限 |

**10 次/小时是硬约束**，直接决定 §4 的节奏：自己用**不申请上线**，靠「低频 + 增量」跑通，
不要按「每分钟轮询」设计。

## 4. 日常运行：一次同步做什么

一个同步周期（建议 **每 6 小时一次**，一天 4 次，远低于 10 次/小时）：

```text
1. 刷新 access_token（refresh_token → token，串行，落盘加密/仅本机）
2. 列白名单目录（逐目录：recentlist 取图片 / videolist 取视频）
   ├─ 逐目录单独计数；目录不在授权范围 → 记 20011，继续下一个
   └─ 任一接口返回 20012/31034（频控）→ 立即停止本轮，下轮再续，不重试
3. 与本地素材库比对 fs_id
   ├─ 已存在 → 跳过（这是「没有时间过滤」时唯一的增量手段）
   └─ 新 fs_id → 进下载队列
4. 下载（见 §5）
5. 本地登记：ffprobe / EXIF 补拍摄时间、时长、宽高 → 素材库
6. 出报告：新增 / 跳过 / 失败(含 errno) / 剩余未下数量
```

**分页**：`imagelist` 用 `page + num`（`num ≤ 1000`）；`videolist` 和 `recentlist` 用
`has_more` + `cursor` 继续翻。**一次同步最多翻 N 页**（建议 N=5），没翻完的记「未完成」，
下轮从记录的位置继续——这是配合 10 次/小时配额的做法。

**只读**：平台侧**不调用**任何删除、移动、重命名、上传接口。网盘是「只进不出」的来源，
清理只在本地素材库做（归档 / 转存冷备前先确认成片已产出）。

## 5. 下载实现要点

- **`dlink` 现取现用**：不要跨周期缓存（8 小时过期，`31360`）。
- **必须带 `User-Agent: pan.baidu.com`**，且**保留完整查询串**（截断会 `31362`）。
- **大文件**：按 `Range: bytes=<已下>-` 断点续传；先写 `*.part`，**大小和 `size` 对上再改名**
  （列表里的 `md5` 是「云端哈希，非文件真实 MD5」，**不能用来校验**）。
- **并发**：下载并发 2–3，单文件串行；失败按 `31045`（刷 token）/`31360`（重取 dlink）/
  其它（退避后下一轮）分类处理，**不自动无限重试**。
- **幂等**：断点文件 + `fs_id` 记录，重复跑同一轮不产生重复素材。

## 6. 素材库与自动剪辑

- 落盘：`data/materials/inbox/<yyyy-mm>/<fs_id>/<原文件名>`（`yyyy-mm` 取 `server_ctime`），只本地、gitignore。
- 每条素材记：`fs_id`、源路径、大小、拍摄时间（本地读）、时长、宽高、来源=`baidu_pan`、
  同步时间、对应的 vlog 项目（可为空）。
- 拍摄时间/地点在**下载后本地读**（§2.1 已说明 API 不返回 EXIF），按天聚合后才能做「一天一卷」。
- 剪辑（ffmpeg，`~/.local/bin/ffmpeg`，静态构建含 libx264/aac）：
  - 竖屏手机素材统一到目标分辨率与帧率，**先做代理（proxy）再剪**，避免大文件卡死。
  - 单段 ≤ 5 秒、卡点、字幕走 `prompts/` 里的模板；成片写回 `data/materials/_out/`。
  - 剪辑是**本地算力**，不占网盘配额；只有「取源片」这一步吃配额。
- 成片发布走 `docs/publishing-sop.md`，不在这里直接发。

## 7. 合规与受限事项

| 事项 | 判断 | 说明 |
|---|---|---|
| 读**作者本人**网盘里的照片/视频 | ✅ 合规 | 自己作品 + 官方 OAuth 授权 + 用户主动授权目录 |
| 手机端「相册自动备份」 | ✅ 合规 | 百度网盘自带能力，作者自己开的 |
| 读他人分享链接 / 转存 | ⛔ **不做** | 官方禁止未经授权下载、传播他人网盘数据 |
| 多人共享开发账号 / 个人网盘会员权益 | ⛔ **不做** | 官方禁止行为 |
| 把网盘当图床 / 搭迁移工具 | ⛔ **不做** | 官方禁止行为，本流程只服务自己出片 |
| 绕过目录授权读权限外目录 | ⛔ **不做** | 会被限权、收回接口权限（官方明确） |
| 抓取范围外的私有文件 | ⛔ **不做** | 只同步 `.env` 白名单里列出的相机目录 |
| 成片对外发布前 | 🔒 人工确认 | 见 `publishing-sop.md`；素材含他人肖像/地标需自行确认 |

**一句话**：这条链路**只能有一个人**——网盘的主人自己。任何「替别人拉素材」「拉别人分享的文件」
的用法都不在这个 SOP 里，也不在代码里。

## 8. 跟现有 issue / 文档的关系

| 文档 | 变化 |
|---|---|
| **#30 iOS 采集 App** | 「相册 0 步自动同步（PhotoKit）」**删掉**，改为「复用百度网盘相册备份」；#30 只剩**分享扩展**（链接入品味库） |
| **#29 个人行为画像库** | 素材库的来源从「iOS 相册直传」改为「百度网盘同步」；采集器成一个独立来源 `collect/baidu_pan.py` |
| `#28 IM 发送层` | 无关系，不入站链接 |
| `docs/topics/篮球vlog-sop.md` | 取素材那一步指向本页 |
| `docs/metrics-feedback-sop.md` | 无关系 |

## 9. 参考（官方文档，抓取于 2026-11-30）

- 平台简介 / 接入流程：<https://pan.baidu.com/union/doc/平台简介/接入流程/>
- 目录授权（本方案用的）：<https://pan.baidu.com/union/doc/使用入门/接入授权/目录授权/>
- 创建应用（含应用名/描述的填写规则）：<https://pan.baidu.com/union/doc/使用入门/创建应用/>
- 授权 FAQ（Q14 回调地址不能是本地）：<https://pan.baidu.com/union/doc/使用入门/接入授权/faq/>
- 权限与配额：<https://pan.baidu.com/union/doc/使用入门/权限与配额/>
- 目录授权：<https://pan.baidu.com/union/doc/使用入门/接入授权/目录授权/>
- 获取图片列表：<https://pan.baidu.com/union/doc/基础网盘服务/获取文件信息/获取图片列表/>
- 获取视频列表：<https://pan.baidu.com/union/doc/基础网盘服务/获取文件信息/获取视频列表/>
- 按上传时间获取文件列表：<https://pan.baidu.com/union/doc/定制化图片能力/按照上传时间获取文件列表/>
- 下载：<https://pan.baidu.com/union/doc/基础网盘服务/下载/>
- 查询用户身份信息及 VIP 权限：<https://pan.baidu.com/union/doc/基础网盘服务/获取用户信息/查询用户身份信息及vip权限/>
- 错误码：<https://pan.baidu.com/union/doc/平台简介/错误码/>

## 10. 落地状态（代码已合并）

```text
src/ai_ops/materials/
├── baidu_pan.py     # HTTP 层：目录授权（show_dir=1 + code2token）、列表、dlink、下载、create_folder
├── layout.py        # 「干净空间」布局：网盘 /ai-ops-auto 六目录 + 本地三层
<<<<<<< HEAD
├── probe.py         # 本地探测：EXIF 拍摄时间（纯 Python）、JPEG 宽高、ffmpeg 时长/分辨率
├── library.py       # 按**拍摄日**分卷、缺失文件检测
├── vlog.py          # 一天素材 → 竖屏 vlog（统一规格 → concat → ASS 标题）
=======
>>>>>>> origin/main
├── credentials.py   # refresh_token → data/materials/.state/baidu_pan.token.json（0600）
├── state.py         # fs_id 去重集合 + 每条素材记录 + 频控窗口（原子落盘）
├── sync.py          # 一次同步的编排：目录隔离、频控即停、大小校验、断点续传
└── cli_commands.py  # ai-ops materials auth / status / list / sync
```

| 命令 | 干什么 | 退出码 |
|---|---|---|
| `ai-ops materials auth` | 目录授权：打印带 show_dir=1 的链接；`--code` 贴回回调 code | 0 / 1 / 2 |
| `ai-ops materials init-dirs [--local-only]` | 建 `/ai-ops-auto/{inbox/{photos,videos},workspace,archive}` + 本地三层 | 0 / 2 |
| `ai-ops materials status [--json]` | 已同步条数、是否在频控窗口、配额档位、同步目录 | 0 |
| `ai-ops materials list [--path P] [--json]` | **只列不下载**，用来验证目录授权通没通 | 0；20011 → 2；频控 → 3 |
| `ai-ops materials sync [--dry-run] [--json]` | 拉增量 → 下载到 `data/materials/` → 登记 → 探测拍摄时间 | 0；全失败 → 1；频控 → 0 且报告 `stopped_early` |
| `ai-ops materials volumes [--days N] [--exif-only]` | 按拍摄日分卷 | 0 |
| `ai-ops materials vlog --day YYYY-MM-DD` | 剪一卷成竖屏 vlog → `workspace/` | 0；该日无素材 → 2 |

落盘布局：

```text
data/materials/
├── .state/state.json                      # fs_id 去重 + 记录 + 频控窗口
├── .state/baidu_pan.token.json            # 0600，不进 .env
├── inbox/2023-11/0000000011/a.jpg         # 按 server_ctime 分月，按 fs_id 分目录
├── _staging/000000000012.part             # 下载中（断点续传）
└── _quarantine/000000000013.part          # 大小对不上，人工看
```

## 10.5 素材库 → vlog（拍摄时间才是分组依据）

**核心事实**：网盘返回的 `server_ctime` 是**上传时间**，不是拍摄时间。
手机备份经常晚上一次性同步一整天的照片，按上传时间分组会把一个星期的素材
全挤进同一卷。所以下载完必须本地再探测一次。

### 探测（`materials/probe.py`）

| 素材 | 拍摄时间来源 | 宽高来源 | 拿不到时 |
|---|---|---|---|
| 照片 | 纯 Python 读 JPEG APP1/Exif：DateTimeOriginal → DateTime | JPEG `SOFn` 段 | `taken_at_source=mtime`（明确标注是兜底） |
| 视频 | `ffmpeg -i` 的 `creation_time` | `ffmpeg -i` 的 `Stream ... WxH` | 同上 |

**这台机器没有 ffprobe**（静态 ffmpeg 构建不带），所以用 `ffmpeg -i` 读 stderr 里的元信息。
**也没有 drawtext**（没编 libfreetype），所以标题走 **ASS 字幕 + libass**，不是滤镜画字。

记录里同时保留 `taken_at`（真拍摄）和 `uploaded_at`（网上传时间），
`taken_at_source` 写明来源：`exif` / `ffmpeg` / `mtime` / `none`。**绝不用上传时间冒充拍摄时间。**

### 选片与成片

```bash
ai-ops materials volumes                 # 按拍摄日列出每一卷（多少人多少视频）
ai-ops materials volumes --exif-only     # 只要真拍摄时间，排除兜底的
ai-ops materials vlog --day 2024-05-01   # 剪这一卷
ai-ops materials vlog --days 7                   # 最近 7 天各出一支
ai-ops materials vlog --day X --photos-only --limit 12
```

成片：竖屏 1080x1920 / 30fps / H.264，写到 `data/materials/workspace/vlog-<日期>.mp4`。

剪辑规则（`materials/vlog.py`）：

1. **照片也上片**：`-loop 1 -t 2.5`；视频 `-t 6`（都是 `VlogSpec` 可调）。
2. **每段先统一规格**再 concat：`scale=...:force_original_aspect_ratio=decrease` +
   `pad` 补黑边——**拉伸不变形**是硬要求，横屏素材进竖屏成片补黑边。
3. **单段失败只跳过这一段**，整支片子照样出；全失败才报错。
4. 中间产物在 `workspace/.work-<day>/`，结束时清理。
5. 成片只写 `workspace/`，网盘同步永远不碰这里。

### 实跑结果（本机 ffmpeg 7.0.2 静态构建，2026-12-01）

素材：3 张照片（含 1 张真 EXIF 竖拍）+ 1 段 8 秒视频，全部「同一天不同时刻拍摄」。
`vlog --day 2024-05-01` → **1080x1920、13.6 秒、4 段**，横屏源补黑边、日期标题烧在画面上 4 秒。

## 11. 待办 / 待实测

1. **[阻塞] 确认 UID 来源**：下载接口必填 `user_id`，`iotqueryuinfo` 只返回 VIP 状态，需找到官方 UID 接口。
2. **[阻塞] 目录授权实测**：授权相册目录后，`recentlist` / `imagelist` 能否列到相册目录（否则 `20011`）。
3. `method=download` 与「查询文件信息 + `dlink=1`」两种取 `dlink` 的方式，选一个实测通过的。
4. 大视频（>50 MB）`Range` 断点续传真实表现与耗时。
5. 百度网盘 App「相册自动备份」完成后，开放平台列表可见的**延迟**（上传完成 ≠ 立刻可列）。
7. 工作台「素材」页：来源、最近同步、新增数量、失败 errno、配额余量（10 次/小时）。
