# Publishing SOP（ai-ops-auto 发布层）

> **文档性质**：这是历史工程笔记和适配器 SOP，不是当前支持承诺。平台成熟度、
> 最后验证日期和 metrics 现状以 [平台能力矩阵](platform-capabilities.md) 为唯一信源。
>
> **发布层抓手 = `PublisherBase` 抽象 + 多平台子类（`ZhihuCliPublisher` / `YoutubeUploaderPublisher` / `ZhihuPublisher` / `ToutiaoPublisher` / `WechatMpPublisher` / `SocialAutoUploadPublisher` / `XhsSkillsPublisher` / `GitHubPagesPublisher`）**。
> 浏览器自动化委托给 Playwright 兼容引擎，不重写底层；fallback 只表示技术适配路径，
> 不保证绕过检测、平台审核或账号限制。
>
> 历史记录：2026-05-17 曾记录 xhs 单篇图文真发。该记录本次未复测，不应当作当前耗时或成功率承诺。

## 一、为什么走 Publisher + CLI/API/浏览器 Adapter，不重写 Chrome MCP

| 维度 | 自研 Chrome MCP（废弃） | Publisher (Playwright / patchright) |
|---|---|---|
| 浏览器栈 | 控用户主 Chrome | 独立 Chromium / Chrome channel / 可选兼容引擎（按 `settings.browser_engine` 切换） |
| 文件上传 | cliclick + NSOpenPanel + keystroke 路径（**8 轮死磕未通**） | `page.set_input_files(path)` 一行调用 |
| 焦点 | 必须 activate 抢前台 | **完全后台**（headless 或 headed 都不抢焦点） |
| 跨平台 | 只 macOS | macOS / Linux / Windows |
| 平台兼容维护 | selectors.yaml 每周修 | 浏览器引擎 + Publisher selector；平台变化仍需回归验证 |
| 多实现 fallback | 没有 | `default_registry` 按 priority 路由；只在确认写操作未开始时 fallback |

> **底层逻辑**：优先复用可审计、可锁版本、能返回机器回执的官方 API/CLI；没有合格 CLI
> contract 时才保留薄浏览器 Adapter。第三方工具的存在不等于稳定能力。

## 二、统一发布流程

```
[1] 上游编排：Article 状态机推进到 READY / SCHEDULED
    POST /articles {topic_id, title, body, content_type, target_account_ids}
        ↓
[2] API/分发层把 (article, account) 笛卡尔积成 PublishJob 落库
    （也可手动 POST /jobs/{id}/run 触发）
        ↓
[3] 发布前 grep 兜底（污点教训）
    grep -rE "TODO|过期版本号|未替换占位符" <article.body>  → 任一命中即 fail-fast
    （worker 的发布前检查已经实现；人工审核仍不能省略）
        ↓
[4] 独立 `ai-ops worker` 扫描到期 job（需 AUTO_PUBLISH_ENABLED=true）并调用 execute_job
    ├─ check_rate_limit（养号期 + 间隔 + 单日上限）
    ├─ get_credential（Fernet 解密 Account.encrypted_credential）
    ├─ default_registry.resolve(platform) → 拿到按优先级排序的 Publisher 列表
    └─ 依次 publisher.publish(account_id, credential, content)
       success=True、effect_applied=True 或 outcome_uncertain=True 任一成立即停止
       只有明确失败、无副作用且结果确定的预检失败才允许切换实现
        ↓
[5] Publisher 内部：调用版本化 CLI/API，或打开浏览器完成平台操作
    （登录、超时、结果确认和敏感输出边界由具体 Adapter 负责）
        ↓
[6] 回写 PublishJob：status=SUCCESS, platform_post_id, platform_url
    Article.status 按所有未被替代的 fan-out job 聚合；全部成功后才是 PUBLISHED
    若有可验证 post identity，再排程后续数据采集
```

> **当前安全语义**：本节描述的 legacy Article 流程仍共用管理 `API_KEY`，其审核状态不能证明
> 独立人工参与；持有该 key 的调用方也能显式执行 `/jobs/{id}/run`。Agent 编排应改用
> [Agent contract v1](agent-contract.md)：它要求独立 human principal、绑定精确内容/目标/排期摘要，
> 并禁止请求者自签。部署者仍须在外部托管 human token，才能让该身份真正代表人。
> `AUTO_PUBLISH_ENABLED=false` 只关闭后台发布扫描；grep 只是辅助检查。“失败立刻重发覆盖”可能造成
> 重复公开内容，v1 exact job 因此禁止走 legacy republish，必须重新计划和审批。

## 三、外部依赖装机 + Publisher 调用契约

### 一次性装机（每台新机器）

```bash
# 1. ai-ops-auto 本身
cd /path/to/ai-ops-auto
uv venv --python 3.12 && . .venv/bin/activate
uv pip install -e .

# 2. 浏览器引擎（默认 playwright_chrome_channel = 复用本机真 Chrome）
PLAYWRIGHT_DOWNLOAD_HOST="https://npmmirror.com/mirrors/playwright" playwright install chromium

# 3. 可选 Playwright 兼容引擎（必须单独验证版本与平台条款）
uv pip install patchright
PLAYWRIGHT_DOWNLOAD_HOST="https://npmmirror.com/mirrors/playwright" patchright install chromium

# 4. social-auto-upload 上游（锁定本轮审计 commit；升级前重新审计许可证与契约）
git init external/social-auto-upload
git -C external/social-auto-upload remote add origin https://github.com/dreammis/social-auto-upload.git
git -C external/social-auto-upload fetch --depth 1 origin 008e4ff66abdf48eb1f4b999272ef979711af436
git -C external/social-auto-upload checkout --detach FETCH_HEAD
# settings.external_sau_path 指向该目录，由 SocialAutoUploadPublisher 子进程调用
# EXTERNAL_SAU_URL 仅限 loopback/可信私网：当前集成本身无认证，禁止直接暴露公网

# 5. 凭证加密密钥
export FERNET_KEY=$(python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")

# 6. 可选：知乎 CLI canary（第三方、精确版本、独立 tool 环境）
uv tool install 'pyzhihu-cli==0.2.4'
# .env: ZHIHU_CLI_ENABLED=true
# ai-ops zhihu-login <account_id>

# 7. 可选：从上游 release 安装并核对 youtubeuploader v1.25.5
# 上游没有 auth-only 命令。在可信终端为每个 account_id 人工预置
# client_secrets.json/request.token；首次授权可能与 private canary 上传绑定，
# 不要在 worker 中触发首次 OAuth。
# .env: YOUTUBE_UPLOADER_ENABLED=true
```

切换浏览器引擎：改 `settings.browser_engine`，可选值：
- `playwright_chromium`：上游 Chromium，最干净
- `playwright_chrome_channel`：使用本机 Chrome channel（默认）
- `patchright`：Playwright 兼容 fork；平台效果与条款需由部署者验证
- `camoufox`：Firefox 衍生引擎，API 不兼容 Playwright，需独立适配和验证

### Publisher 调用契约（所有平台共用 `PublisherBase`）

所有 Publisher 子类实现这 4 个方法：

| 方法 | 用途 | 调用入口 |
|---|---|---|
| `login(account_id, credential)` | 平台相关的登录/既有状态验证；有些适配器更新 DB credential dict，有些只使用磁盘 profile | `POST /accounts/{id}/login`；显式终端登录可能另有 CLI |
| `publish(account_id, credential, content)` | 单次发布，`content` 是平台无关的 `PublishContent` | `POST /jobs/{id}/run` → `worker.execute_job` |
| `health_check(account_id, credential)` | 登录态 / 风控感知，返回 `AccountHealth` | `scheduler.health.check_all_accounts`（默认每天 02:00） |
| `collect_metrics(post_id, post_url, credential)` | 数据采集（显式 `supports_metrics=True` 后 override；默认不支持并跳过，绝不伪造 0） | `scheduler.metrics.collect_one` / `POST /jobs/{id}/collect` |

调用方都通过 `default_registry.resolve(Platform.XXX)` 拿 Publisher 列表（按 priority 排序）。只有
`success=False`、`effect_applied=False` 且 `outcome_uncertain=False` 的确定无副作用失败才会 fallback；
其余三种停止条件分别是成功、已发生副作用或结果未知。

### 支持的平台 / Publisher 对应表

| Platform | 主力 Publisher（priority） | 加固 / fallback Publisher | 备注 |
|---|---|---|---|
| `XIAOHONGSHU` | `SocialAutoUploadPublisher`（10） | `XhsSkillsPublisher`（20） | 均无 post ID；只有前者未启动时才可 fallback，启动后需人工对账 |
| `DOUYIN` | `DouyinOpenApiPublisher`（4，默认关闭） | `BrowserVideoPublisher`（5，默认关闭）→ `SocialAutoUploadPublisher`（10） | [抖音操作流程](#抖音投稿与归档) |
| `BILIBILI` | `BilibiliToolPublisher`（5，flag 默认关闭） | `SocialAutoUploadPublisher`（10） | bilitool 0.1.3 CLI canary，见 §三-E；关闭 flag 时只有 SAU |
| `KUAISHOU` | `KuaishouOpenApiPublisher`（5，flag 默认关闭） | `SocialAutoUploadPublisher`（10） | 官方 API canary，见 §三-E；关闭 flag 时只有 SAU |
| `WECHAT_VIDEO` | `SocialAutoUploadPublisher`（10） | — | 仅 SAU HTTP `/postVideo`；当前集成无认证、无 post ID |
| `YOUTUBE` | `YoutubeUploaderPublisher`（5，flag 默认关闭） | — | v1.25.5 receipt canary；当前没有 SAU fallback |
| `TIKTOK` | — | — | TikTok 国际版使用视频成品页的 [官方收件箱草稿交付](platform-capabilities.md)，创作者在 App 确认投稿 |
| `ZHIHU` | `ZhihuCliPublisher`（5，flag 默认关闭） | `ZhihuPublisher`（10） | CLI 0.2.4 canary；只有 preflight 安全失败才回退浏览器 |
| `TOUTIAO` | `ToutiaoPublisher`（10） | — | 开源缺口，自建 |
| `WECHAT_MP` | flag 全关：`WechatMpPublisher`（10）。`EASEL_WECHAT_PUBLISHER_ENABLED`：`EaselWechatPublisher`（5，只建草稿）。`WECHAT_MP_API_PUBLISHER_ENABLED`：`WechatMpApiPublisher`（5，官方 API 真发布） | 下一优先级适配器 | 两个 flag 都开时 Easel 在前（同为 5，按注册 id 排序），官方 API 路径不会被走到；浏览器路径只保存草稿 |
| `GITHUB_PAGES` | `GitHubPagesPublisher`（10） | — | dry-run 默认开启；受控图片根目录 + 仓库锁 + commit 路径/SHA 对账 |

## 三-A、头条号 Publisher（自建，开源缺口）

> **历史决策**：当时使用的 social-auto-upload 版本没有头条上传器，因此仓库增加了
> `PublisherBase` 浏览器适配器。该选择不代表当前平台可用性，见能力矩阵。

### 接入位置 + 调用契约

```
src/ai_ops/
└── publishers/
    └── toutiao.py          # ToutiaoPublisher 单文件实现：login / publish / health_check
```

- 注册：`publishers/registry.py` → `reg.register(Platform.TOUTIAO, ToutiaoPublisher, priority=10)`
- 触发：`POST /accounts/{id}/login`（首登扫码）/ `POST /jobs/{id}/run`（发布）
- 凭证：`{"cookies": [...]}`（Playwright cookies list），由 `accounts/store.py` Fernet 加密落 `Account.encrypted_credential`，**不落任何文件**

### 头条号自动化的 4 个工程坑（**新平台 Publisher 必查清单**）

> 历史调试记录归纳了以下 selector/流程问题；它们可能随平台 UI 改版而失效。

| # | 坑 | 真相 | 修法 |
|---|---|---|---|
| 1 | 点 `.article-cover-add` 没反应 | **必须先填标题+正文**，cover 抽屉才会弹 | Publisher 顺序固定：title → content → cover |
| 2 | cover 触发的不是 file picker | 弹出**全屏抽屉**（`.byte-drawer-wrapper`），抽屉里有 hidden `input[type=file]` | `set_input_files(.upload-image-panel input[type=file])` + 点抽屉「确定」按钮（`size-large` 不是 `size-huge`），不要走 `expect_file_chooser` |
| 3 | 「预览并发布」点了但作品管理后台没新文章 | 这个按钮**只是进入预览页**！预览页**还有一个**「确认发布」按钮才是真发到服务端 | `_do_publish` 必须**两次 click**：先「预览并发布」等 3-5s，再「确认发布」 |
| 4 | `page.fill(.ProseMirror, md_text)` 把 markdown 当纯文本显示 | ProseMirror 是富文本编辑器，需要结构化节点 | `markdown.markdown(md)` 转 HTML → `ClipboardEvent('paste', {clipboardData})` 派发到 `.ProseMirror`，编辑器自动解析成 h/p/code/table 节点（见 `_paste_html_to_prosemirror`） |

### 头条号平台策略限制（不是 ToutiaoPublisher 的锅）

| 元素 | 状态 | 解决 |
|---|---|---|
| `<a>` 外链 | **paste 时被剥除** | 上游 prompts 强制用"访问 xxx.com"纯文本，**不出 markdown 链接语法** |
| `<em>` 斜体 | **被剥除** | 同上，prompts 里禁用 `*斜体*` |
| `<strong>` 加粗 | HTML 结构保留，**视觉效果不明显**（CSS reset 压平） | 接受，平台行为 |
| 标签字段 | **头条号文章没有标签** | Publisher 收 `content.tags` 但发布时忽略；可考虑接入"合集"代替 |
| 封面在文章详情页 | 不直接显示（feed/作品管理列表才显示缩略图） | 平台设计，正常 |

### 验收时的关键 SOP

**只看提交按钮完成不够**。当前 `ToutiaoPublisher` 会到作品管理后台
`https://mp.toutiao.com/profile_v4/graphic/articles` 读取严格匹配的 `/item/{id}/` 公网链接；只有拿到
数字 post ID 与规范公开 URL 才返回成功。抓不到时进入 `outcome_uncertain`、停止自动重试，并要求人工
核对作品列表。专用账号 canary 仍需额外确认作品列表数量和公网可见性，mock 契约不是平台证据。

## 三-B、知乎 Publisher（CLI canary + 浏览器 fallback）

> **当前决策**：已接入第三方 `pyzhihu-cli==0.2.4` 的受控 canary，但默认关闭；它使用的
> 仍是非官方消费端接口。历史浏览器调试次数和 CLI 源码测试都不构成当前真发证据。

### 接入位置 + 调用契约

```
src/ai_ops/
└── publishers/
    ├── zhihu_cli.py        # 外部 CLI 薄适配、版本/隔离/结果不确定语义
    └── zhihu.py            # Playwright fallback + collect_metrics
```

- 注册：`ZHIHU_CLI_ENABLED=true` 时 CLI priority=5；Playwright priority=10
- CLI 登录：`ai-ops zhihu-login <account_id>`，每个账号使用独立 HOME；这是 CLI 路径唯一会
  显示二维码的入口，禁止 cookie argv。登录流程与 worker 使用同一个账号操作锁。登录态留在该
  HOME 的磁盘文件中，不进入 Fernet 数据库密文。在线验证后命令输出
  `zhihu:id:<whoami.id>`；operator 必须向 `PATCH /accounts/<account_id>` 提交
  `{"external_account_id":"zhihu:id:<whoami.id>"}`，服务会将其写入 Account.profile；登录命令不会自动修改数据库。
- API 登录：启用 CLI canary 时，`POST /accounts/{id}/login` 只验证上述 HOME 是否已经登录；
  未登录会提示执行终端命令，不弹二维码，也不会自动改走 Playwright 登录。
- 浏览器 fallback 凭证：`{"cookies": [{"name": "z_c0", ...}, ...]}`，作为 DB credential blob
  由 Fernet 加密；它与 CLI 的独立 HOME 是两条不同登录路径。
- 数据采集：`collect_metrics` 直接走 `https://www.zhihu.com/api/v4/articles/{post_id}`，只需 cookie，不需要签名

### CLI 0.2.4 canary 边界

- Agent exact 计划会把上述公开稳定账号身份纳入 target、审批展示和 `plan_digest`；worker 只在
  当前 `whoami.id` 与批准身份一致时启动 article 写进程。身份缺失、非法或漂移都属于写前失败。
- 仅接 `article`；视频/音频拒绝，topic 只读 `extra.zhihu_topic_ids` 的数字 ID。
- 只允许受控 `ZHIHU_CLI_ASSET_ROOT` 内、非 symlink、经验证的 JPEG；正文设 60 KB 上限。
- 上游没有 write `--json`、stdin/`--content-file`、`--config-dir` 或 idempotency key。
- 只有 `rc=0 + Article published marker + /p/<同一数字ID>` 才算 SUCCESS。
- `article` 子进程启动后发生 rc 非 0、超时、rc=0 无 ID 或输出损坏，一律
  `outcome_uncertain=True`，job 进入需人工核验的 FAILED，不 fallback、不自动 retry。
- Markdown 会先转 HTML，但上游仍额外套 `<p>`，正文也会出现在本机进程 argv；长文和复杂格式
  必须在专用账号 canary。正式主链路要等待上游补 `--content-file --format html --json --config-dir`。

### 知乎专属的 2 个工程坑

| # | 坑 | 真相 | 修法 |
|---|---|---|---|
| 1 | **`button:has-text("发布")` 误命中「发布设置」** | playwright `has-text` 是 substring 匹配，"发布设置"4 字也含"发布"，命中第一个 enabled 的是「发布设置」按钮 → 触发的是右侧发布设置面板（自动保存草稿+URL 跳 /edit） | **必须用 `:text-is("发布")` 精确文本匹配**——这条新规适用于所有用文字定位发布按钮的 Publisher |
| 2 | 发布完跳 `/p/{id}/edit` 或 `/p/{id}` 区分 | `/edit` 后缀 = 草稿；裸 `/p/{id}` = 公开页 | 抓 `PublishResult.platform_url` 时**必须看后缀**；`/edit` 转人工核验，不能自动重发 |

### 知乎与其他平台对比（验收质量）

| 维度 | 知乎专栏 | 头条号 |
|---|---|---|
| 编辑器引擎 | **DraftJS** (`.public-DraftEditor-content`) | ProseMirror (`.ProseMirror`) |
| Markdown paste | `ClipboardEvent('paste')` 兼容 | `ClipboardEvent('paste')` 兼容 |
| h1/h2 分级 | **正确分级**（`#` → h1, `##` → h2） | 部分降级 |
| 代码块语法高亮 | 支持 | 不支持 |
| 表格 | 支持 | 支持 |
| **外链 `<a>`** | **保留** | **被剥除** |
| 加粗 `<strong>` | 转其他样式（原 strong 标签数 0，有损耗） | 结构保留但视觉压平 |
| 封面 | feed 列表展示 + 详情页 hero img | 仅 feed / 作品管理列表显示缩略图 |
| 发布按钮 | **单步**（一次 click 即发布） | **两步**（预览并发布 → 确认发布） |
| 标签字段 | 文章话题（手动添加，非必填）+ 投稿至问题 | **无** |

### 验收时的关键 SOP

抓取 `platform_url` 时**必须 strip `/edit` 后缀**校验：
- 命中 `/edit` → 还是草稿，状态不算"已发布"（应进入人工核验且禁止自动重发；TODO 见 §九）
- 裸 `/p/{id}` → 真公开

## 三-C、YouTube Publisher（官方 API CLI canary）

> **当前决策**：已接入 `youtubeuploader v1.25.5`，但默认关闭且未真发。
> 只有专用频道 private canary 和平台端可见验证都通过后才可以扩大。
> 当前 OAuth profile 没有经审计的只读 channel identity 探针，因此仅保留 legacy canary，
> Agent v1 exact renderer 暂停。

- 注册：`YOUTUBE_UPLOADER_ENABLED=true` 时 CLI priority=5；SAU priority=10。
- 凭证：`YOUTUBE_UPLOADER_PROFILE_ROOT/account_<id>/` 目录权限 `0700`，
  `client_secrets.json` 和 `request.token` 权限 `0600`。
- 输入：只允许受控 `YOUTUBE_UPLOADER_ASSET_ROOT` 内的单个本地视频；元数据
  写临时 JSON，标题/正文/token 内容不进 argv 或 `raw_response`；`request.token` 的文件路径会作为
  `-cache=...` 参数传给子进程。
- 授权：上游没有 auth-only 命令。`POST /accounts/{id}/login` 只验证预置文件；首次 OAuth 必须由人
  在可信终端完成，并将可能与授权绑定的第一次 private canary 当作真实写操作审核。
- 回执：只认 `-metaJSONout` 中的合法 video ID。ID 与请求 privacy 一致时确认成功，即使进程随后
  非零或超时，也保留 `published_partial/reconcile` 证据且绝不重传；privacy 不匹配时保留 ID/URL，
  返回失败并标记 `effect_applied=True`，转人工对账。
- 无合法回执：只要写进程已启动就进入 `outcome_uncertain`，不 fallback、不自动 retry；确认
  未启动的预检失败会作为确定失败返回。当前没有第二个 YouTube Publisher 可供 fallback。

2020-07-28 后创建且未经审核的 API 项目，通过 `videos.insert` 上传的
视频会被限制为私有；不得把本地请求了 `public` 当成实际公开证据。
见 [YouTube Data API `videos.insert`](https://developers.google.com/youtube/v3/docs/videos/insert)。

## 三-D、微信公众号 Publisher（自建，persistent_context 路径）

> **历史决策**：曾观察到 `storage_state` 跨进程登录态不稳定，因此实验性路径使用
> `launch_persistent_context`。优先采用平台官方 API；浏览器路径仍可能失效，且当前为 Stub。

### 接入位置 + 调用契约

```
src/ai_ops/
└── publishers/
    └── wechat_mp.py        # WechatMpPublisher：login + health_check，publish 阶段 1 限 draft
```

- 凭证：`{"profile_dir": "/abs/path/to/wechat_mp_<account_id>", "last_login_at": "..."}`
  - 路径本身不算敏感数据，但走统一的 Fernet 加密通道，保持架构一致
  - 默认 `profile_dir = settings.data_dir / "browser_profiles" / "wechat_mp_<account_id>"`
- 浏览器：`p.chromium.launch_persistent_context(user_data_dir=profile_dir, ...)` （不是 `launch()`！）

### 三条候选路径（决策记录）

| 选项 | 证据状态 | 适用 |
|---|---|---|
| A. 切换 `settings.browser_engine=patchright` | 未建立当前真平台成功率 | 仅在条款允许的测试账号 canary |
| **B. 官方 API**（推荐） | 需按官方资质、配额和审核验证 | 服务号 + 认证 + 内容上传 API |
| C. 半自动：人工登录 + Publisher 调 API | 未建立当前真平台成功率 | 需保留人工最终确认的场景 |

当前 `WechatMpPublisher` 走 A（persistent_context + 当前 browser_engine）。

### 已知坑（提前固化，等回归时省时）

| # | 坑 | 应对 |
|---|---|---|
| 1 | `storage_state` 模式 cookie 跨进程失效 | 必须 `launch_persistent_context` |
| 2 | 浏览器路径被平台拒绝或要求重登 | 优先走官方 API；否则停用并重新验证适配器 |
| 3 | mp 后台是 iframe 嵌套布局 | 编辑器 selector 要用 `page.frame_locator(...)` |
| 4 | 群发不可撤回 + 每天次数限制 | 阶段 1 死命只做 `upload-draft`，**不实现 send-draft** |

### 重启清单（账号到位后 4 步）

1. `POST /accounts` 创建 mp 账号 → `POST /accounts/{id}/login` 触发扫码（窗口启动 `launch_persistent_context`）
2. 如果还跑不通 → 停止操作，核对平台条款和能力矩阵，再决定是否在测试账号验证其他引擎
3. inspect 后台图文编辑器拿 selector（套 `ZhihuPublisher` 经验，预计含 iframe `frame_locator`）
4. 实现 `_do_publish` 仅做"存草稿"（**不实现 send-draft**，阶段 1 不群发）

## 三-E、抖音 / 快手 / B 站 Publisher（官方 API 与 CLI canary，默认关闭）

> **当前决策**：三个适配器都已接入 registry，但**默认关闭**。抖音与快手未经真实账号 canary；
> B 站 bilitool 路径 2026-11-28 做过一次，发布被平台拒绝（code `21590`，见下文）。
> 各自启用后 priority=5，排在 SAU 浏览器路径（priority=10）之前；关闭时行为与此前完全一致。
> 只有专用测试账号 canary 通过后才可以开启。

| 平台 | 主力 Publisher（flag 开启时） | 实现 | 登录方式 |
|---|---|---|---|
| `DOUYIN` | `DouyinOpenApiPublisher`（4，`DOUYIN_OPEN_API_ENABLED`） | 官方开放平台视频发布 API | `POST /accounts/{id}/login` = 用 `refresh_token` 换新 `access_token` |
| `KUAISHOU` | `KuaishouOpenApiPublisher`（5，`KUAISHOU_OPEN_API_ENABLED`） | 官方开放平台视频发布 API | `POST /accounts/{id}/login` = 刷新并轮换令牌 |
| `BILIBILI` | `BilibiliToolPublisher`（5，`BILITOOL_ENABLED`） | 第三方 `bilitool==0.1.3` CLI | 可信终端 `bilitool login --export`，再 `POST /accounts/{id}/login` 导入 |

### 共同约定（三个适配器）

- **让路**：账号存的不是该适配器的凭证（例如 SAU 浏览器会话）时，`health_check` 返回
  `UNKNOWN`，`publish` 返回可 fallback 的失败（`effect_applied=False`）。开启 flag 不影响
  现有 SAU 账号。
- **`login` 端点的语义随 flag 改变**：API 适配器启用后它是 `pubs[0]`，
  `POST /accounts/{id}/login` 对该账号执行的就是令牌刷新（或 bilitool 的 cookie 导入）。
- **写路径不自动重试未知结果**：公开写请求已发出但回执不可读（超时、非 JSON、
  「服务内部错误」类结果码）时返回 `outcome_uncertain=True`，worker 不 fallback、不 retry，
  转人工核验后再决定是否重发。只有确认请求未发出的失败才可重试。
- **无指标回流**：三个适配器都不声明 `supports_metrics`，采集任务不会伪造数据。
- **预检失败不发请求**：凭证不完整、素材不在受控 asset root 内、符号链接、文件为空或超限，
  都在发出任何请求之前作为确定失败返回。
- 凭证值只存在于加密的 credential 中，不进 argv、日志、回执、`error` 或 `raw_response`。
  `httpx` 的 INFO 级请求日志会输出完整 URL（含 query 中的 token），`setup_logging` 已把
  该 logger 钉在 WARNING；把凭证放进 URL 的适配器（快手、公众号 API）在建立客户端时也会
  各自钉一次，所以没走 `init_observability()` 的入口（脚本、把这个库嵌进别的应用）同样不漏。
  这是钉在 logger 自身上的级别，不随 root logger 变化；不要显式把 `httpx` 的级别调回 INFO。

### 抖音官方 API（`douyin_open_api`）

- **准入**：正式网站应用须在能力实验室获批「代替用户发布内容到抖音」，目标作者另行授权
  `video.create.bind`。该能力详情页列出党政机关或事业单位主体、政务或媒体内部使用场景，并标明该能力不支持沙盒。
  个人账号可走创作者中心。[官方能力详情](https://developer.open-douyin.com/capacity-center-page/capacity-detail/7224121299067469881) [#8 的结项记录](https://github.com/PeterGuy326/ai-ops-auto/issues/8#issuecomment-7232567353)
- **另一条官方路径同样不对个人开放（2026-11-29 读[发布能力使用规范](https://developer.open-douyin.com/docs/resource/zh-CN/dop/operation-standard/platform-capabilities/useclue)）**：
  面向「用户自己创作后发布」的 SDK / H5 投稿能力，准入为主体为注册满 1 年且注册资本 ≥ 50 万的
  企业（个体工商户不开放）、正式应用、应用类型仅创作工具 / 社区 / 硬件配套 / 游戏，并且内容只传到
  抖音的编辑页，**由用户在抖音里手动点发布**；应用上线转正还要求官网完成 ICP 备案且备案主体与
  开发者主体一致。个人主体选项需在控制台核验。SDK / H5 能力属于另一条需审批的产品路线。
- 凭证：`{"client_key", "client_secret", "refresh_token"}`；`open_id` 由刷新接口返回。
- 令牌：`access_token` 15 天，`refresh_token` 30 天且**不轮换**。需每 15 天内执行一次
  `POST /accounts/{id}/login`。账号健康检查用现存令牌调用 `userinfo`，仅在回执中的 `open_id`
  匹配时确认账号已授权。少了 `user_info` 权限或回执无法核对时，检查结果为未知。
  [官方用户信息接口](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/account-permission/get-account-open-info)
- 输入：单个本地视频（mp4/webm/mov/avi）。可选 `content.extra`：`douyin_cover_tsp`、
  `douyin_private_status`（0 公开 / 1 自见 / 2 好友可见）、`douyin_download_type`。
- 回执：官方返回的 `item_id` 作为 post ID。**不写 `platform_url`**：官方文档没有给出
  分享 URL 的构造规则，不自行拼接。
- **未确认点**：分片上传的 `part_number` 官方只写「分片序号」、示例值为 `1`，没有写明基数。
  实现按 1 起始，与官方示例及四个独立实现（Rust / TypeScript / PHP / Python）一致；但网关
  先校验令牌，假令牌探不出平台对 `0` 的反应，**未经平台实证**，首次真机 canary 必须确认；
  `text_extra` 话题定位、`micro_app_id`、`publish_way`（立即/定时/私有）未接入。

### 快手官方 API（`kuaishou_open_api`）

- **准入**：开发者资质认证（企业/法人/管理员信息，平台审核）+ 应用审核 + 接口权限审核
  （scope `user_video_publish`）。
- **个人身份不能入驻（2026-11-29 读官方文档）**：[开发者入驻](https://open.kuaishou.com/platformDocs/newGuide/entry)
  写明「根据图示完成企业信息、法人信息、管理员信息的填写」，「审核通过后即可进入管理中心创建应用」；
  入驻页的主体类型单选为「企业 / 个体工商户 / 事业单位 / 党政机关 / 民办非企业 / 社会团体 /
  律师执业机构 / 基金会 / 其它」（取自开放平台前端，2026-11-29），没有个人。页面上的「身份证」
  是管理员的实名，不是个人主体。接口权限须在应用详情页单独申请并审核通过，否则用户授权时报
  `INVALID_SCOPE`（[常见问题](https://open.kuaishou.com/platformDocs/other/commonProblem)）。
- **与抖音不同**：`/openapi/photo/publish` 是服务端直接发布，不需要用户在 App 里再点一次
  （[创建视频](https://open.kuaishou.com/platformDocs/openAbility/contentManagement/createAVideo)）。
  所以有企业或个体工商户主体的话，快手是可以做到全自动发布的平台；个人不行。
- 凭证：`{"app_id", "app_secret", "refresh_token"}`。
- 令牌：`access_token` 48 小时；`refresh_token` **一次性**——每次刷新返回新的 refresh_token，
  旧的立即作废。因此 `login` 把新旧两个令牌**一起**写回，并且**只有 `login` 会刷新**：
  worker 与健康探测不持久化凭证变更，在那里刷新会让库里存的 refresh_token 当场失效。
  需每 48 小时内执行一次 `POST /accounts/{id}/login`；逾期需重新完成用户授权。
- 输入：单个本地视频；**封面必填**，`content.extra.kuaishou_cover` 指向 asset root 内的
  jpg（<10MB）。标题与正文必填。
- 上传：`start_upload` 返回 `upload_token` 与上传网关 `endpoint`，视频字节按官方设计走
  **明文 `http://`** 上传网关（不是 https）。小于 10MB 直接上传，更大的文件按 ≤10MB 分片
  （`fragment_id` 从 0 起），最后 `complete` 合并。`endpoint` 只接受裸主机名，拒绝
  scheme / 端口 / IP 字面量 / 可被解析器读成数字的标签（`0x7f.1`、`127.1` 等）；
  **不校验该主机名解析到哪里**。
- 回执：`result == 1` 且带 `photo_id` 才算成功。`play_url` 在转码完成前为空，此时
  成功但不写 `platform_url`。
- `100100402` 一个码两种含义（用户被封禁 / 超过当日请求上限），按确定拒绝处理，不重试。
- **未确认点**：发布后不调用 `photo/info` 轮询转码状态（需要额外 scope，且作品已存在）。

### B 站 bilitool CLI（`bilitool`）

- **性质**：第三方 CLI（`timerring/bilitool`，MIT），走 B 站**未公开的 member 接口**，
  不是开放平台。接口随时可能变，随时可能触发风控。
- 版本固定 `0.1.3`：之后的版本去掉了 `--copyright`，所有投稿都会被标为转载。
- 隔离：每个 `account_id` 一个独立 venv（`BILITOOL_PROFILE_ROOT/account_<id>/venv`），
  因为上游把登录态写死在自己的包目录内。cookie 是该 venv 内的磁盘敏感文件，不受
  Fernet 加密保护，目录权限 `0700`、文件 `0600`。
- 回执：**退出码不可信**（服务端拒绝的投稿也会退出 0）。成功只认 stderr 中的
  `upload success!\tbvid:BV...` 回执行。
- **平台拒绝可以识别**：上游只在投稿接口返回非 0 `code` 之后，才打一行
  `[ERROR] - [<时间> bilitool] - <平台消息>`，随后正常退出。这一行 + 退出码 0 + 没有
  Traceback = 投稿被拒绝、稿件未创建，适配器报**确定失败**（`outcome=rejected`，
  不重试、可回退到下一个 Publisher）。其他没有 bvid 的情况（Traceback、超时、无输出）
  仍是**结果未知**，不回退、不重试、转人工。
  不自动重试的原因：worker 重试的是同一份内容，只会再被拒一次，耗尽预算还会把账号
  健康降级。平台消息本身不落库（可能回显投稿元数据），只记长度。
- **2026-11-28 实测：平台已停用该工具的投稿**。真实账号扫码登录、预上传、分片上传、
  完成上传全部成功，最后投稿接口返回 `code 21590`「投稿工具已停用，…使用官方投稿
  平台」，账号上没有产生稿件。这是平台策略，不是登录态、参数或网络问题；重试无效。
  另外 B 站上传线路的 TLS 握手是间歇性故障：既会让启动时的线路探测崩溃（退出码 1，
  在上传之前），也可能在上传中途崩溃（例如取 upload_id 那一步，带 Traceback、退出码 1）。
  后者发生在已经开始写之后，所以适配器报**结果未知**而不是拒绝——这是对的，视频字节
  可能已经部分上传。用 `content.extra.bilibili_cdn_line` 指定线路可跳过探测，但避免不了
  上传中途的故障，也**无法绕过 21590**。因此同一条 canary 重跑两次得到不同结果是正常的：
  `outcome=rejected` 是平台的最终答复，`outcome=unknown` 多半是线路故障，先核对再重发。
- 不接入 `append`（分P）子命令：它以 `verify=False` 调用两个 `http://` member 接口并发送
  `access_key`，会主动降低凭证的传输安全。
- **官方 Open Platform 走不通（对个人）**。2026-11-29 读完全部官方文档（不需要登录：
  `GET https://openhome.bilibili.com/arcopen/user/open-doc/view?id=4` 返回整棵文档树，每篇
  叶子带 Markdown 原文地址）。「入驻」文档写明**「暂未开通个人开发者的申请入驻」**：必须先做
  企业资质认证（营业执照 + 盖章公函），再创建应用，且应用地址的 ICP 备案主体须与入驻主体
  一致。视频稿件投递的每个接口（预处理 / 分片上传 / 合片 / 封面 / 提交）都是
  `Scope: ARC_BASE`「需要申请权限」+「需要用户授权」。所以**没有企业主体就拿不到
  `client_id`，这条路径不可用，不实现适配器**。
  合同本身已经清楚，留给将来有企业主体的人：网页授权
  `account.bilibili.com/pc/account-pc/auth/oauth?client_id&gourl&state` → `code` →
  `POST api.bilibili.com/x/account-oauth2/v1/token`（`refresh_token` 一次性，每次刷新轮换）；
  签名 2.0 = 6 个 `x-bili-*` 头按字典序拼 `key:value\n`、去末尾换行、`app_secret` 做
  HMAC-SHA256 放 `Authorization`；`video/init`（签名）换 `upload_token` →
  `openupos.bilivideo.com/video/v2/part/upload`（只凭 `upload_token`，裸二进制，分片号从 1 起）
  → `video/complete`（签名）→ `archive/add-by-utoken`（签名，返回 `resource_id` 即 BV 号）。
  官方另有 `/mock/...` 沙盒，但同样要求应用已获对应 scope。
- 结论：**个人账号目前没有可用的 B 站自动发布路径**。bilitool 被平台拒绝，官方 API 需要企业
  资质。注册表里的 SAU 浏览器 fallback 同样是第三方投稿自动化，从未用真实账号验证过，
  不能假定它不受同样的限制。要发 B 站请走创作中心网页手动投稿。

**手动投稿包：`scripts/bili_pack.py`。** 内容已经定稿、只差投稿时，用一份 JSON 脚本一次生成
`video.mp4`、`cover.jpg` 和 `投稿清单.md`（按投稿页顺序列出标题、分区、简介、标签和核对项），
再由人打开创作中心逐项粘贴：

```bash
python scripts/bili_pack.py check --script my-pack.json   # 只校验，不写任何文件
python scripts/bili_pack.py build  --script my-pack.json --out <输出目录>
```

- 视频是无声图文卡：1080×1920 竖屏，每页 5 秒，H.264 + 静音 AAC 音轨，没有背景音乐和配音。
- 脚本字段：`title`、`desc`、`tags`、`cover_title`、`cover_sub`、`tid`、`slides`（每页
  `kicker`、`title`、`lines`）。标题 ≥80 字、简介 ≥250 字、标签合计 ≥200 字或某行正文超出
  一行宽度时**不生成任何文件**，退出码 1；脚本读不了或缺字段退出码 2。
- 同一份脚本多次生成的文件逐字节相同（背景源固定了旋转速度和随机种子），适合放进
  工单附件或复核留档。
- 只依赖 ffmpeg（需含 libass、libx264、aac），不需要模型 key，不联网，**不上传任何东西**。
- 字体：文字用 Noto Sans SC（fontconfig 解析）。换机器后如果画面里没有文字，先确认
  `fc-match "Noto Sans SC"` 能命中。

### 验收时的关键 SOP（canary 清单）

0. 用脚本走前两步，它只做到「登录可用」为止，不发布，并且会把登录失败的**真实原因**
   打印出来（`POST /accounts/{id}/login` 出于安全只回同一句通用提示）：

   ```bash
   # 凭证从标准输入读，不进 argv / shell 历史 / 进程列表
   echo '{"app_id":"…","app_secret":"…","refresh_token":"…"}' \
     | python scripts/canary_prepare.py prepare kuaishou --name ks-canary
   python scripts/canary_prepare.py prepare bilibili --name bili-canary   # 不读凭证
   ```

   同名账号再次执行会复用并覆盖凭证；修好问题后用 `--account-id <id>` 只重新验证。
1. 用专用测试账号，不碰运营账号；`ai-ops doctor` 确认对应 flag 已出现在
   `safety.publication` 的 `enabled_capabilities` 中（开关打开时该项为 `warn`）。
2. API 适配器：先完成平台准入与接口权限审核，写入凭证，执行一次
   `POST /accounts/{id}/login`，确认 `health_check` 返回 `HEALTHY`。
3. bilitool：在隔离 venv 中安装 0.1.3，可信终端登录并导入 cookie，确认 `health_check`。
   venv 要按账号的**真实 `account_id`** 建，所以先建账号再装。
4. 发一条 canary：到平台端人工确认作品存在、内容与标题一致；对照回执中的 post ID。
   发布命令需要 `--yes`，并且走正式链路（素材 → 审批 → 分发 → job），风控与留痕照常：

   ```bash
   python scripts/canary_prepare.py publish kuaishou --account-id <id> --video data/canary.mp4 --yes
   ```

   - **养号期**：新账号 `NURTURE_DAYS`（默认 7）天内被风控延后，这是预期行为；专用测试账号
     可以在自己的部署里把它调小。同一账号两次发布至少间隔 `PUBLISH_MIN_INTERVAL_SECONDS`（默认 4 小时）。
   - **回退**：适配器在发出任何请求之前失败（封面缺失、素材不在 asset root 内等）时，worker
     会接着用下一个 Publisher（SAU 浏览器路径）发同一条内容，job 一样显示成功。脚本会读出
     job 的 `publisher_kind`，不是被测适配器时判为不通过；在 UI 上手动分发时要自己核对这个字段。
5. 发第二条，在上传阶段断网，确认结果是「可重试、未发布」；再在发布请求阶段断网，
   确认结果是「结果未知、不重试、转人工」，且平台端没有重复作品。
6. 关闭 flag，确认同一账号回落到 SAU 路径且行为与此前一致。

## 三-F、浏览器 RPA 视频 Publisher（个人账号路径，默认关闭）

> **定位**：四个平台的官方发布接口都不对个人开放（见平台矩阵与 §三-E），个人账号只剩
> 「在创作者后台网页里手动投稿」这一条合规路径。`BrowserVideoPublisher` 用真实 Chrome
> 驱动这个后台：填表、点平台自己的提交按钮。它不伪装客户端、不改指纹、不绕平台风控；
> 平台一旦拦截（例如 B 站对第三方投稿工具的 `21590`），按平台给的结果如实返回。
>
> **状态**：B 站已真机跑通（2026-11-30，稿件 `BV18f12zEE2Q`）；抖音 / 小红书 / 视频号
> 已配置流程与选择器候选，但**选择器未经真机校准**。
> `BROWSER_VIDEO_PUBLISHER_ENABLED=false` 默认关闭，开启后 priority=5，排在 SAU 路径之前。

### 1. 登录：一次扫码，之后复用 profile

```bash
# 二维码截图写到 Windows 可打开的目录，扫完自动删除；会话留在 data/browser_profiles/
# --timeout 0 = 一直等到扫码，二维码每 45 秒刷新一张；过期会自动点“点击刷新”
python scripts/browser_login.py bilibili --profile main --timeout 0
# 也可以直接开可见窗口（WSLg），人在窗口里扫码或用密码登录：
python scripts/browser_login.py bilibili --profile main --timeout 0 --headed
# 账号 id 命名（与 publisher 的目录推导一致）：
python scripts/browser_login.py bilibili --account-id 12 --timeout 1800
```

- 目录：`data/browser_profiles/<platform>_<profile>/`；已加入 `.gitignore`，里面就是登录态，
  等同敏感文件。创建时权限 `0700`，不要复制、提交或打包。
- publisher 侧凭证：`{"profile": "main"}`（或任意合法目录名）；不传则用 `acc_<account_id>`。
  凭证里**不存** cookie——cookie 只在 profile 目录里。
- `POST /accounts/{id}/login` 调 `publisher.login()`，它只验证 profile 还有效，**不会**开二维码；
  二维码永远由人在可信终端跑上面的脚本。会话失效时 API 返回「登录态已失效」。
- 会话目录不存在或上传页被踢回登录页时，`publish` 返回 `effect_applied=False, retryable=True`
  的失败——**没有发出任何写请求**，worker 可以回退到该账号的下一个 Publisher（SAU）；这不是
  「结果未知」，不会把账号健康降级。

**登录页实测（2026-11-29，本机 headless 真 Chrome，未登录状态）**：

| 平台 | 二维码位置 | 仍处于未登录的判据 | 状态 |
|---|---|---|---|
| B站 | passport 页 `.login-scan__qrcode` | 该元素可见 | 已实测 |
| 抖音 | `#douyin_login_comp_scan_code_qrcode img` | `#douyin_login_comp_scan_title`（“扫码登录”）可见 | 已实测 |
| 视频号 | `open.weixin.qq.com/connect/qrconnect` iframe 内 `img.qrcode` | `iframe[src*="qrconnect"]` 存在 | 已实测 |
| 小红书 | 创作平台登录页**只有短信登录**；`www.xiaohongshu.com` 在当前离线环境直接返回 `300012 当前网络存在风险` | `text=短信登录` | **此网络不可用**：不绕过风控，需换被平台接受的网络/账号；短信登录需要人工收码，脚本不支持 |
| 快手 | 未定位（`cp.kuaishou.com/profile` 当前是营销页） | — | 未验证；不在视频 publisher 的 SITES 里 |

抖音创作者中心可能在原 URL 显示登录墙。只有页面出现创作者中心已登录控件且登录墙已消失，工作台才确认该会话。
空白页和页面异常返回待验证。用本人会话登录后核对页面上的抖音号与项目目标账号。

### 2. 发布流程（所有平台共用）

`goto(upload_url)` → 登录墙检查 → 设视频文件 → 等标题框（最长 180 s，等浏览器读完视频）
→ 填标题/简介 → 逐个填标签并回车 → 选分区（`content.extra.tid_name` / `category`）
→ 选创作声明（`content.extra.declaration`）→ 上传封面（`content.extra.cover`）
→ 在 `expect_response` 里点提交 → 从提交响应取 post id。

**B 站实测补充（2026-11-30，真实账号，真 Chrome）**：

- 提交按钮是 `<span class="submit-add">立即投稿</span>`，不是 `<button>`；投稿接口是
  `/x/vu/web/add/v3`（回执路径按 `/x/vu/web/add` 子串匹配）。
- **封面必填**：没有封面时点「立即投稿」不会发出任何提交请求（控制台只留一句
  `提交稿件检测失败 undefined`）。因此发布器在点击前检查 `steps["cover"]`，缺封面直接返回
  「确定失败、可重试」，不会变成「结果未知」。封面流程：`.cover-module .cover-empty` →
  「拖拽图片或点击上传」→ 隐藏的 image input → `完成` → 弹窗「确认同步」→ 再点一次 `完成`；
  只有 `.cover-module .cover-img` 出现才算成功。
- **创作声明必填**，只在 `content.extra["declaration"]` 指明原文时才选（canary 用
  「内容无需标注」）；发布器不猜内容类型。
- 分区新界面只列**一级分区**（如 `科技数码`），没有 `野生技术协会` 这类二级项。可给
  `content.extra["category_parent"]` 先点一级；二级名不存在时 `steps["category"]` 记录
  `科技数码（无二级 野生技术协会）`，以一级分区提交。
- 候选命令：`.select-controller`；选项 `div.drop-list-v2-item`；创作声明选项 `li.bcc-option`。
- 真发结果：同一条 canary 于 2026-11-30 提交成功，稿件 `BV18f12zEE2Q`（审核中），
  创作中心「全部稿件 14 / 进行中 1」。

- **成功只认平台自己的提交响应**：B 站 `data.bvid`、抖音创作者中心投稿 `POST` 的成功状态和数字作品 ID、小红书 `data.note_id`
  或 `data.id`、视频号 `data.objectId`。toast、跳转、「没报错」都不算。
- **点了提交但没拿到回执** → `outcome_uncertain=True, retryable=False`，worker 不 fallback、
  不自动重试，先到平台后台核对。**提交按钮一直不可点**（例如分区没选、视频还在读）→
  请求从未发出，按确定失败、可重试返回，`steps` 里记录卡在哪一步。抖音实际点击前先做可点击性检查，
  实际点击开始后的异常统一作为未知回执处理。
- 一次只发一个本地视频（`content.videos` 长度必须为 1，≤8 GiB）；多视频/图文会被拒绝，
  不会打开浏览器。
- 两个平台差异：抖音上传后自动跳到发布页（标题框出现即视为表单就绪）；小红书需要先在
  「上传视频」页签；“分区”只有 B 站有。

### 3. 契约测试与真机验收（新平台必走）

```bash
# 1) 单元契约（不启动浏览器）
.venv/bin/python -m pytest tests/test_browser_video.py -q

# 2) 真机探测：打印每个候选选择器命中数，导出 page.html / page.png
python scripts/browser_probe.py bilibili --profile main
python scripts/browser_probe.py xiaohongshu --profile main --url "https://creator.xiaohongshu.com/publish/publish?source=official"

# 3) 只填表、不提交，截图给人看（B 站要带封面、创作声明和一级分区）
python scripts/browser_canary.py bilibili --pack "/mnt/c/.../B站-自动投稿为什么失效" \
  --declaration "内容无需标注" --category-parent "科技数码"

# 4) 看过截图后再真发（公开、不可撤销）
python scripts/browser_canary.py bilibili --pack "..." \
  --declaration "内容无需标注" --category-parent "科技数码" --submit
```

验收判据：

- [ ] `browser_probe.py` 里 video/title/desc/tag/submit 至少各有一个候选命中，且提交按钮是
      平台真正的投稿按钮（不是“保存草稿”“预览”）；
- [ ] `prepare` 模式截图里标题、简介、标签、分区、创作声明与素材包一致，封面已出现在封面槽；
- [ ] `--submit` 返回 `platform_post_id`，用该 id 打开 `platform_url` 能看到这条作品；
- [ ] 删掉 profile 再跑一次，得到「登录会话不存在」的确定失败，且浏览器没有启动；
- [ ] 平台出现风险提示/验证码时立即停手，把截图和返回结果记录下来，不当成成功。

### 4. 风险边界（必须写进运维预期）

- 平台可能把「工具发起的投稿」本身当作违规（B 站 2026-11-28 的 `21590` 就是这么拒的）。
  这台机器不做规避：不改 UA、不注入指纹、不模拟人工随机轨迹以外的绕过。
- 同一账号发布间隔仍受 `PUBLISH_MIN_INTERVAL_SECONDS` 限制；建议一平台一次 canary，
  确认成功后再接第二条。
- profile 目录是账号资产：丢失只需重新扫码；泄露等于账号会话泄露，按敏感文件处理。

### 抖音投稿与归档

1. 抖音开放平台于 2026-12-03 公布了个人账号 `douyin-open-cli`。2026-12-04 安装的官方最新版为
   `1.0.11`，其 `video --help` 与配套 Skill 列出 `list`、`parse`、`text`。发布公告提到投稿，
   实机版本尚无可调用的视频或图文投稿子命令。用 `ai-ops douyin cli-status` 核对当前能力及本地授权。
   本人扫码登录后，可用 `douyin-open-cli video list --count 10` 核对近期作品。登录状态和作用域与
   开放 API 的 `video.create.bind` 授权分别核对。项目抖音发布继续使用以下已接通的入口。
   [官方公告](https://developer.open-douyin.com/forum/synthesize/post/6b11b48ad8bbe09fad62690b) · [官方安装指南](https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli/douyin-open-cli-installation-guide.md)
2. 在「账号管理」登记本项目要投稿的抖音号。手动路径直接打开抖音创作者中心并核对当前抖音号。
   若使用已授权的浏览器 canary，在可信终端运行 `python scripts/browser_login.py douyin --account-id <id> --headed`，
   与执行端共用 `DATA_DIR`。浏览器适配器开启时，工作台「验证凭证」会核对浏览器账号已保存的会话。官方 API 路径先核验已获批的
   `video.create.bind` 授权，账号登录接口刷新并保存令牌，状态检查走现存令牌。登记、浏览器会话确认和 API 权限是三类证据。
3. 由人复核目标账号、最终视频、标题、简介和可见范围。手动路径从工作台导出或下载审核后的素材包，
   在创作者中心上传、预览并由有权限的人提交。项目普通视频稿的任务路径使用 `POST /articles/{id}/approve`
   和 `POST /articles/{id}/distribute`，指定同项目账号。发布开关、配额和账号健康检查仍生效。
   要校准浏览器选择器，使用 `python scripts/browser_canary.py douyin --account-id <id> --pack <目录>`；
   这会把素材上传到站点，只适用于获准上传的专用测试素材。仅查授权状态时访问创作者主页，保持素材本地。
4. 区分受理、失败和未知。官方 API 的上传响应只产生 `video_id`，创建作品后 `item_id` 才证明投稿受理。
   浏览器以创作者中心投稿响应确认受理。明确的创建拒绝保留平台错误码，同稿不改走浏览器或 SAU；平台明确限流时可在
   原路线按退避重试。点击后丢回执、响应无法验证或缺作品 ID 时暂停自动重试与适配器回退，先核对创作者中心的作品管理。
5. 在「发布计划」打开原任务证据，保留目标账号、回执阶段和作品 ID；用同一任务的人工核验记录补入审核中、已公开、
   已拒绝或仍未知与依据。公开状态由创作者中心核验。纯手动投稿没有任务时，确认公开后用
   `POST /accounts/{id}/import-published` 按原账号回填作品 ID 或公开链接。账号、站点和作品仍未核实时保留待核对状态。

#### 一篇文章生成图文和竖屏视频

1. 用工作台稿件 ID 或本地 Markdown 生成一份本地预览包。用稿件 ID 时记录项目、来源 ID、版本时间和正文摘要。
   每次为输出指定一个新目录。按需通过重复的 `--evidence` 选用最多四张已审核的本地 JPG、PNG 或 WebP。
   渲染依赖 `svg2png`、中文字体和 FFmpeg。视频默认是同一套图文卡片的静音版，带可单独使用的 SRT。
   加 `--narrate` 可使用本机 Windows 中文语音或 `espeak-ng`；无中文语音时返回错误。

   ```bash
   ai-ops douyin cli-status
   ai-ops douyin prepare --article-id 123 --out ./data/review/douyin-123-v1
   ai-ops douyin prepare --markdown ./article.md --topic-id 2 --out ./data/review/douyin-md-v1
   ```

2. 用 `preview.jpg` 核对卡片顺序，用 `caption.txt` 核对发布文案，打开 `video.mp4` 查看读速、
   字幕、边距和证据图。手动图文投稿可依序选用 `carousel/` 的竖屏 PNG。第一张为封面。
   编辑原稿后重新生成预览包，保留原稿、配图和对应视频的版本关系。
3. 在同一工作台环境，按所需体裁把预览包登记为指定账号的待审稿。
   重复登记同一包、同一体裁、同一账号和同一可见范围时复用已有记录。
   默认仅自己可见，公开稿使用 `--visibility public`。图文和视频分别审稿与分发。

   ```bash
   ai-ops douyin stage --pack ./data/review/douyin-123-v1 --account-id 7 --format carousel
   ai-ops douyin stage --pack ./data/review/douyin-123-v1 --account-id 7 --format video
   ```

4. 此类稿件通过已启用的抖音官方 API 投稿，需要获批应用及账号授权 `video.create.bind`。上传前核对素材摘要与顺序。
   图文按卡片顺序逐张上传，收齐图片 ID 后创建一次作品。图文与视频都以 `item_id` 证明受理。
   提交状态未知时先到创作者中心核实。受理、审核和公开按上文归档。
   [官方图片上传](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-image-text/image-upload) · [官方创建图文](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-image-text/create-image-text/)

仓库里的 TikTok 国际版使用 `video.upload` 向收件箱交付草稿，`publish_id` 用于查询传输进度，由创作者在 TikTok 完成投稿。
[TikTok 上传说明](https://developers.tiktok.com/docs/en/content-posting-api-reference-upload-video) [TikTok 传输状态](https://developers.tiktok.com/docs/en/content-posting-api-reference-get-video-status)

2026-12-04 证据：全新 Chrome 会话访问抖音创作者中心主页和上传页均返回 HTTP 200，原路由上的扫码登录标题可见，
登录后的发布控件与视频输入控件均未出现。测试环境的 `MockTransport` 经本地人工审批及任务执行覆盖受理、明确拒绝、回执丢失和归档。
实号授权、实际上传、投稿、公开状态仍待验。开发环境只读盘点未找到绑定的抖音账号、浏览器 profile 或获批 API 测试配置。
`video.create.bind` 能力详情明确标注不支持沙盒。视频上传和创建文档均给出正式地址。
[官方能力详情](https://developer.open-douyin.com/capacity-center-page/capacity-detail/7224121299067469881) [上传视频](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/upload-video) [创建视频](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/video-create)

## 四、二维码递交（首次登录 / cookie 失效）

`POST /accounts/{id}/login` 默认调用当前优先级最高的 `publisher.login()`，具体行为由该 Adapter 决定。
同时开启抖音开放 API 与浏览器适配器时，未配置抖音开放平台凭证的账号验证已保存的浏览器会话。
支持 headed 浏览器扫码的 Adapter 可能开窗，但不能把它概括成所有平台的统一行为。尤其是启用
知乎 CLI canary 时，该 API 只验证独立 HOME 中的现有登录态；二维码必须在可信终端显式运行
`ai-ops zhihu-login <account_id>`。YouTube 路径也只验证预置 OAuth 文件，不会在 API/worker 中授权。
通用 API 登录从读取旧凭证、调用 Adapter 到加密写回新凭证，全程持有与发布、探活和指标采集相同的
账号操作锁；支持的显式 CLI 登录也使用该锁。锁繁忙时 API 返回通用 HTTP 409，不会并发消费同一
profile 或把内部锁路径、Adapter 错误和凭据写入响应。

**已规划增量（main.py 注释已留 TODO）**：SSE 推送二维码 PNG 到 `/accounts/{id}/login/stream`，由前端展示，避免依赖 headed 窗口。在那之前，本地调试时若终端二维码糊：

```bash
# 1. 等 Publisher 写出 PNG 二维码（如使用 SAU 子进程，落在 settings.external_sau_path/cookies/...）
QR=$(ls -t cookies/{platform}_acc_{account_id}_*qrcode*.png | head -1)

# 2. sips 放大到 600x600（手机 APP 扫码更稳）
sips -Z 600 "$QR" --out /tmp/qr_big.png

# 3. 两入口同时给用户
open -a Preview /tmp/qr_big.png        # macOS 大图
# AI 对话里 Read /tmp/qr_big.png       # 多模态展示
```

`POST /accounts/{id}/login` 的 Adapter 调用超时阈值为 5 分钟
（`asyncio.wait_for(..., timeout=300)`），超时返回 HTTP 408。对实际会启动浏览器/扫码子进程的
Adapter，先确认上一个进程已经退出，再由用户显式决定是否重试，避免并发登录流程。

## 五、数据落库 schema — 对齐 `PublishJob`

发布层的状态全部落在 `PublishJob` 表（`src/ai_ops/core/models.py`）。关键字段：

```python
class PublishJob(Base):
    id: int
    article_id: int                    # FK → articles.id
    account_id: int                    # FK → accounts.id
    platform: Platform                 # xiaohongshu / zhihu / toutiao / wechat_mp / ...
    status: JobStatus                  # pending / running / success / failed / retrying / dead
    publisher_kind: str                # social_auto_upload / xhs_toolkit / ...
    attempts: int                      # 已尝试次数
    max_attempts: int                  # 默认 3
    platform_post_id: str | None       # 平台侧 ID（如知乎 article_id）
    platform_url: str | None           # 发布后真实 URL
    error: str | None                  # 失败原因
    raw_response: dict                 # publisher 返回的原始 dict（含 final_url 等）
    scheduled_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
```

对应的 `Article` 侧状态机：`DRAFT → READY → SCHEDULED → PUBLISHING → PUBLISHED`（异常路径 → `FAILED` / `DEAD`）。

**重发覆盖语义**：
- 当前实现会新建一个 `PublishJob`（不沿用旧 job），并用旧 job 的
  `superseded_by_job_id` 指向替代任务。
- 该字段只记录控制面关系，不代表平台端旧内容已删除。是否编辑、删除或重新发布必须由人先核对
  平台真实状态，不能假设所有平台都具有相同能力。
- 旧 job 如果记录了 `outcome_uncertain` 或 `effect_applied`，重发请求必须在
  人工核对平台后显式传 `POST /jobs/{id}/republish?platform_checked=true`。
  该参数只是持有管理 key 的调用方声明“已核对”，系统没有审批者身份、签名或二次授权证据；
  不得把它当作强制 human gate。

## 六、通知矩阵（事件 → 触发点 → 收件人）

当前已有 webhook/lark-cli 通知适配器，但两者都发送到部署级全局目标
（`FEISHU_WEBHOOK_URL` / `LARK_CLI_CHAT_IDS`），不会根据 Account owner 自动私聊。平台权限与
实际投递仍取决于部署配置。下表明确区分已接线事件和规划项：

| 事件 | 状态 | 触发点 | 当前目的地 | 消息模板 |
|---|---|---|---|---|
| 单条发布成功 | 已接线 | `worker.execute_job` 中成功分支 | 全局 webhook / lark-cli 目标 | `已发布：account_id={aid} 在 {platform} 发布《{title}》 {url}` |
| 单条发布失败 | 已接线 | `worker.execute_job` 中失败分支 | 全局 webhook / lark-cli 目标 | `job_id={jid} 发布失败：{error}` |
| 登录态失效 | 已接线 | `health.check_all_accounts` 返回需告警状态 | 全局 webhook / lark-cli 目标 | `account_id={aid} 登录态失效，请处理登录` |
| 内容污点（grep 兜底命中） | 未接线 | 发布前检查 | 规划中的全局目标 | `article_id={aid} 正文含 {match}，发布已 abort` |
| 一轮 fanout 完成 | TODO | 批处理 callback | 规划中的全局目标 | `article_id={aid} fanout 完成：成功 {n_ok} / 失败 {n_fail}` |

> 产品目标是关键发布事件可见；当前并非所有事件都已接线，也没有按负责人 DM 的路由模型。

## 七、跟内容中枢的拉通

ai-ops-auto 内部数据流（前置 `Topic`/`Article` 已在 `content/manager.py`）：

```
发布前: content_mgr.transition_status(article_id, ArticleStatus.READY)
       # worker 在平台调用前执行内容污点检查

发布中: worker.execute_job(job_id)
       └─ article.status = PUBLISHING（自动转移）

发布后:
  成功: PublishJob.status = SUCCESS, platform_post_id, platform_url 落库
        + Article.status 按 fan-out job 聚合（全部成功后才是 PUBLISHED）
        + 同一终态事务写入固定 1h / 24h / 7d MetricsCollectionTask
        + worker 数据库扫描按 lease / 重试 / deadline 执行数据采集飞轮
        + 尝试发送已配置的通知
  失败: PublishJob.status = RETRYING（attempts < max_attempts）或 DEAD
        + 失败联动：24h 内 3 次 DEAD → Account.health 升级到 BANNED，暂停 7 天
        + 尝试发送已配置的通知
  内容污点: 当前 job 进入非重试失败路径，不调用 Publisher
```

## 八、风险与对策

| 风险 | 对策 |
|---|---|
| 内容污点（错链接 / TODO / 错版本号溜出） | worker 发布前检查 + 人工审核；关键词检查不等于完整内容安全系统 |
| 笔记发了发现内容错 | 先停 worker 并确认平台端状态；由人决定编辑/删除/重发，并在 PublishJob 留完整审计 |
| Cookie 过期 | `scheduler.health` 每天 02:00 全量 health_check；通知仅在 adapter/目标配置有效时投递 |
| BANNED 永久锁死 | 7 天内 worker 始终禁止发布；到期后每日只读探活，仅明确 `HEALTHY` 恢复，`UNKNOWN` 或任何不健康结果继续保持 BANNED。API 的 `health_recheck_at` 只表示可探测时间，不表示可发布 |
| 同账号操作并发 | publish、通用 API/支持的显式 CLI login、health check 与 metrics 通过 `DATA_DIR/locks/accounts` 下的内核文件锁串行访问同一 profile；所有进程必须共享同一个 `DATA_DIR`。publish/login 有界等待，health 跳过繁忙账号，自动 metrics 延后繁忙任务；探活写回前还会复核 RUNNING job、凭证和健康版本，避免陈旧结果覆盖 |
| 二维码超时（5 分钟） | 登录返回 408；确认旧进程退出后，由用户显式决定是否重试 |
| 平台改版（selector 失效） | 知乎/头条/公众号的 selector 集中在各 `*Publisher.py` 顶部常量；SAU 上游负责 xhs/抖音等 selector 维护 |
| **误发**（自动点了发布按钮） | `AUTO_PUBLISH_ENABLED=false` 仅关闭后台发布扫描；审核状态流 + 外部 human gate + 单平台 canary。事故后停 worker、撤销管理端访问并人工处置 |
| 平台拒绝自动化或页面变化 | 停止自动发布并人工核对；fallback 只能处理适配器故障，不能绕过平台限制 |
| 通知 webhook 调用频次过高刷屏 | 使用现有滑窗去重；阈值和真实投递行为需在部署环境验证 |
| 凭证泄露 | DB credential blob 用 Fernet；`FERNET_KEY` 走密钥管理。外部 CLI HOME/OAuth/cookie/浏览器 profile 不在该加密边界内，另用文件权限和主机隔离；任一密钥泄漏都需独立轮换 |
| CLI 退出 0 但无 post ID | 不作为成功证据；标记 `outcome_uncertain`，停止 fallback/retry，人工对账 |

## 九、待办（参考）

### 历史实现记录（不等于当前平台承诺）
- [x] PublisherBase 抽象 + `default_registry` 路由 + priority fallback
- [x] 小红书图文真发有 2026-05-17 历史记录（本次未复测）
- [x] 头条号 `ToutiaoPublisher` 真发链路打通（4 个工程坑闭环）
- [x] 知乎 `ZhihuPublisher` 真发链路打通（2 个工程坑闭环，比头条号省 4 次失败）+ `collect_metrics` 走 Web API
- [x] `runtime/playwright_factory` 多浏览器引擎切换（playwright / chrome channel / patchright / camoufox）
- [x] 凭证 Fernet 加密落库 + 解密管线（`accounts/store.py`）
- [x] `PublishJob` 状态机 + 重试 + 失败联动 Account.health 升级
- [x] `schedule_daily_health_check` 02:00 全量探活
- [x] 发布后指标排程代码路径（只在 Publisher 有可验证 post identity/metrics 时构成真闭环）

### TODO
- [x] `WechatMpPublisher._do_publish` 草稿保存路径（**不实现 send-draft**）；当前只有 mock 契约，
  selector/草稿后台回执仍需专用账号 canary，不能称为正式发布
- [x] `worker.execute_job` 发布前污点词兜底（仍需扩展为可配置规则）
- [x] webhook/lark-cli 通知基础适配与去重（真实投递需部署端验证）
- [ ] `POST /accounts/{id}/login/stream` SSE 推送二维码 PNG（前端展示，去 headed 依赖）
- [x] `ToutiaoPublisher` 仅在作品管理后台返回严格 `/item/{id}/` 时确认成功；未确认结果转人工对账
- [x] `ZhihuPublisher` 严格解析 `/p/{id}` 并拒绝 `/edit` 草稿/异常 URL
- [x] `PublishJob.superseded_by_job_id` 与手动重发覆盖追踪
- [ ] 多平台横向扩展：百家号 / 搜狐号（套用 §三-A / §三-B 的工程坑清单 + 验收 SOP）
- [ ] 小红书"编辑已发布笔记"能力（开源缺口，预计自建 `XhsEditPublisher` 复用 cookie）
