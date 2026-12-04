# CLI Adapter 选型与迁移

> 最近审计：2026-08-11。结论来自源码、包元数据和官方 API 文档，没有使用真实账号执行写操作。
> “CLI 可调用”不等于“可作为发布成功依据”；最终成熟度仍以[平台能力矩阵](platform-capabilities.md)为准。

## 决策原则

CLI 是 Publisher 的一种执行后端，不是新的控制面。一个发布 CLI 只有同时满足以下条件才可进入
主链路：

1. 来源、许可证、固定版本和供应链可审计。
2. 登录与写操作分离；凭证不进入 argv、日志或任务回执。
3. 能返回机器可读的 `post_id`/URL，或能做可靠的 read-after-write。
4. 超时、取消、进程回收和输出上限明确。
5. “可能已写入但未确认”能表达为 `outcome_uncertain`，并阻断 fallback/retry。

本项目期望的归一化回执是：

```json
{
  "ok": true,
  "state": "published",
  "platform": "example",
  "post_id": "123",
  "url": "https://example.test/posts/123",
  "adapter_version": "1.2.3",
  "verified_at": "2026-08-10T00:00:00Z"
}
```

没有 post identity 的写操作最多是 `unknown`，不能落 `SUCCESS`。

## 平台矩阵

| 平台 | 候选 | 回执与边界 | 决策 |
|---|---|---|---|
| 知乎 | [`pyzhihu-cli 0.2.4`](https://pypi.org/project/pyzhihu-cli/) | 社区 Alpha，并非知乎官方 CLI；文章/想法/提问写命令无稳定 JSON 回执 | 已接 feature-gated canary；严格解析 ID，unknown 禁止 fallback/retry |
| 小红书 | [`xhs-cli 0.1.4`](https://pypi.org/project/xhs-cli/) | 图文有 `--json`，但 stdout 混 Rich 进度；无视频/定时 | 后续可选图文 canary，先补纯 JSON contract |
| 小红书 | [`redbook-cli 0.2.0`](https://pypi.org/project/redbook-cli/) | 图文/视频/定时，但没有结构化发布 ID，并会下载预编译二进制 | 不进主链路 |
| 小红书 | [`flow-xhs 0.1.2`](https://pypi.org/project/flow-xhs/) | JSON/JSONL 较完整，但没有可审计源码和许可证 | 拒绝默认集成 |
| 小红书 | [`xiaohongshu-mcp`](https://github.com/xpzouying/xiaohongshu-mcp) | 活跃但仍是本机 Chrome/Rod 自动化，不是官方接口 | 只允许 localhost、版本锁定、tool allowlist 和严格 readback 的可选插件 |
| 抖音 | [官方 AI CLI](https://developer.open-douyin.com/docs/resource/zh-CN/ai-platform/advanced-usage/douyin-ai-cli-doc) · [官方 MCP 服务广场](https://developer.open-douyin.com/docs/resource/zh-CN/dop/ability/mcp-service/mcp-service-desc) · [官方创建视频](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/video-create) | 公开 CLI/MCP 文档未查到作品投稿。开放 API 需获批能力和作者 `video.create.bind` 授权，受理返回作品 ID | 已接默认关闭的 `douyin_open_api`，未经实号验收；受控个人账号路线见[抖音投稿与归档](publishing-sop.md#抖音投稿与归档) |
| 视频号 | [官方「视频号」文档专区](https://developers.weixin.qq.com/doc/channels/) / [视频号权限集说明](https://developers.weixin.qq.com/doc/oplatform/Third-party_Platforms/2.0/product/channel_authority.html) | 没有对外开放的内容发布接口：专区是视频号小店 / 本地生活商家的电商接口；第三方平台可申请的视频号权限集只有留资、直播数据、达人数据、商品橱窗 4 个（页面 2026-06-30 编辑） | 不实现官方 API。个人账号只能用视频号助手网页 / App 手动发表；SAU 浏览器路径保留为 fallback，无真发证据 |
| 抖音/快手/小红书/B 站/视频号 | [`social-auto-upload@008e4ff`](https://github.com/dreammis/social-auto-upload/commit/008e4ff66abdf48eb1f4b999272ef979711af436) | 当前 main 已标 MIT，但旧审计 pin 仍缺 post ID/URL；B 站路径还可能运行时下载/更新 biliup | 保留兼容 fallback；禁止跟随 main 和运行时自更新，先补结构化回执 |
| B 站/抖音/小红书/视频号 | 本项目 `BrowserVideoPublisher`（`BROWSER_VIDEO_PUBLISHER_ENABLED`，默认关闭） | 真实 Chrome + 个人扫码会话驱动平台创作者后台，提交后只认平台提交响应里的 post id；不伪装客户端、不绕风控 | 个人账号唯一可自动化路径；B 站优先，选择器用 `scripts/browser_probe.py` 真机校准；其余三平台选择器未验证 |
| 快手 | [官方 OpenAPI](https://open.kuaishou.com/platform/openApi) · [开发者入驻](https://open.kuaishou.com/platformDocs/newGuide/entry) · [创建视频](https://open.kuaishou.com/platformDocs/openAbility/contentManagement/createAVideo) | OAuth + `user_video_publish` 等权限，可形成 upload/publish/photoId/readback 链路；`photo/publish` 是服务端直接发布，不需用户在 App 里确认。入驻只接受企业 / 个体工商户 / 事业单位等有证照的主体，没有个人主体（2026-11-29 读文档与入驻页） | 已接 default-off 内置适配器 `kuaishou_open_api`（未 canary）；需资质认证与接口权限审核；个人身份拿不到 app_id；`ks-miniprogram-ci` 只是小程序构建上传，不适用 |
| B 站 | [官方 Open Platform](https://openhome.bilibili.com/doc) | 提供视频稿件投递（预处理 / 分片上传 / 合片 / 提交）、查询、沙箱和 webhook；全部为 `ARC_BASE`，需企业主体入驻 + 应用申请权限 + UP 授权 | 不实现：官方「入驻」写明暂未开通个人开发者，个人账号拿不到 `client_id`。当前用 bilitool 0.1.3 作 default-off canary（2026-11-28 实号被平台拒绝 `21590`）；`biliup` 不接入 |
| B 站 | [`biliup 1.2.2`](https://pypi.org/project/biliup/) | 社区上传器；底层能得到 aid/bvid，但 CLI 回执仍不够稳定 | 不再作为首选；只在固定版本和 JSON/readback shim 后 canary |
| B 站 | [`bilitool 0.1.3`](https://github.com/timerring/bilitool) | MIT 第三方 CLI，走未公开 member 接口；成功只由 stderr 的 bvid 回执给出，退出码不可信 | 已接 default-off canary `bilitool`（未 canary），每账号独立 venv；不接 `append` |
| B 站 | [`bilibili-cli 0.6.2`](https://pypi.org/project/bilibili-cli/) | 读取/互动为主，只发文字动态，不上传视频 | 可选读取 Adapter |
| 微信公众号 | [官方草稿/发布 API](https://developers.weixin.qq.com/doc/offiaccount/Publish/Publish.html) | 草稿 ID、publish ID 和状态轮询边界明确，但账号类型/认证资格受限 | 自建官方 API 插件优先；先验证账号当前权限 |
| 微信公众号 | [`ghostwriter-cli 0.1.1`](https://pypi.org/project/ghostwriter-cli/) | 基于官方 API 只写草稿箱，不执行最终群发 | 可选 `draft` Adapter；不能冒充 `published` |
| 百家号/搜狐号 | 无已核验的可信独立发布 CLI | 百家号需先在账号后台确认当前官方合同/资格；搜狐号有条件账号可用内容同步权益 | 保留 default-off Stub；有官方同步/API 权益时优先，不猜测私有接口 |
| TikTok 国际版 | [官方 Content Posting API](https://developers.tiktok.com/products/content-posting-api) | 草稿传输用 `publish_id` 查询，创作者在 TikTok 收件箱确认投稿 | 视频成品页已接默认关闭的 `video.upload` 草稿交付，未注册直接投稿 Publisher |
| TikTok | [`tiktok-uploader 1.2.0`](https://pypi.org/project/tiktok-uploader/) | Playwright CLI，无 post ID/URL/JSON，失败退出语义不可靠 | 仅浏览器 fallback 候选 |
| YouTube | [`youtubeuploader v1.25.5`](https://github.com/porjo/youtubeuploader/releases/tag/v1.25.5) | 基于官方 Data API；`-metaJSONout` 可得到 video resource/ID | 已接 default-off canary；receipt 是成功边界，当前没有 SAU fallback |
| GitHub Pages | `git` + 固定 `pnpm|npx`；默认关闭的 [`gh v2.97.0`](https://github.com/cli/cli/releases/tag/v2.97.0) 验证 | `gh` 没有 Pages 专用子命令；固定 `gh api` 先校验站点，再按精确 commit 查询 deployment，最后用非秘密 marker 读取公网 URL | 已接 default-off Experimental 验证纵切；只有离线 mock 契约，未连真实 remote/Pages，不能升 Stable |

YouTube 还有平台级前置条件：2020-07-28 后创建且未经审核的 API 项目，通过
`videos.insert` 上传的视频会被限制为私有，需要完成 Google 审核才能公开。见
[YouTube Data API `videos.insert`](https://developers.google.com/youtube/v3/docs/videos/insert)。
`youtubeuploader` 上游没有只做授权、不上传的 auth-only 命令；首次 OAuth 必须由运维人员在可信
终端预置，必要时把第一次 private canary 视为可能产生真实视频的人工审核操作。

跨平台聚合候选 `huimei` 虽声称覆盖多平台并提供 JSON，但默认模式会连接第三方云服务创建任务，
且包中没有相应平台 uploader；不作为可独立审计的本地发布后端。

## 迁移次序

### Wave 0：控制面语义（本轮）

- `PublishResult.outcome_uncertain` 成为一等字段。
- unknown 写结果停止 Publisher fallback 和 durable retry。
- CLI 子进程统一要求版本门禁、argv list、最小环境、超时/取消回收、脱敏回执。
- SAU/XhsSkills 这类无 post identity 的旧 CLI 不再把 `exit 0` 伪装成 SUCCESS；
  进程启动后一律 unknown，且不再把正文/命令输出落入任务回执。
- 知乎 0.2.4 作为默认关闭的 canary，Playwright 保持 rollback 路径。

上述停止语义已经覆盖迁移后的 CLI/Git Adapter。旧 Playwright Adapter 仍是 Experimental；
它们没有全部完成相同的“写入是否开始”建模，不能仅凭本节推断异常后一定能安全 fallback。

### Wave 1：有 post identity 的路径

1. **已落地**：GitHub Pages 只允许固定 `pnpm|npx`/git argv，用本地 commit SHA
   与 source branch 的 `git ls-remote` 对账。live 流程持有仓库级跨进程锁，commit 路径
   必须与本任务文章/图片精确一致；每次 transport 使用不可猜的一次性 URL alias，并显式关闭
   follow-tags/submodule/signed/push-option 扩展。默认关闭的 `gh 2.97.0` 验证使用固定
   [`gh api`](https://cli.github.com/manual/gh_api) argv 调用 GitHub Pages REST：写前校验站点，
   仅在 `public=true` 时允许写；push 后按精确 commit 查询 deployment，再从目标 URL 用禁压缩、
   raw 分块有界响应回读本轮非秘密 marker。实际执行的是按 SHA-256 验收后生成的本轮私有只读
   `gh` 副本。这个实现只有
   离线契约测试，尚无真实 remote/Pages canary，因此继续标 Experimental。
2. **已落地**：`youtubeuploader` 每账号隔离 OAuth 文件，固定 v1.25.5，解析
   `-metaJSONout` video ID；默认关闭，等专用频道 private canary。
3. **已落地（默认关闭；canary 被平台拒绝）**：B 站 `bilitool==0.1.3` 版本门禁 canary，每账号
   独立 venv，只认 stderr 的 bvid 回执；退出码不可信。它走未公开 member 接口，
   `biliup` 不再作为主路线。
   2026-11-28 真实账号 canary：登录、健康检查、上传全部成功，发布被平台以 code `21590`
   （“投稿工具已停用”）拒绝，未产生稿件，所以这条路径当前不可用于真发。
   官方 Open Platform 2026-11-29 读完全部文档后确认**不可用于个人**：「暂未开通个人开发者
   的申请入驻」，稿件接口全部需要企业主体 + `ARC_BASE` 申请。不实现适配器；合同与结论见
   [Publishing SOP §三-E](publishing-sop.md)。
4. **已落地（默认关闭，未 canary）**：抖音与快手的官方视频发布 API 各接了一个
   default-off 适配器（内置 Publisher，未走 Plugin SDK），带分片上传、确定/未知结果语义、
   令牌刷新路径的离线契约测试。抖音需获批应用能力和用户授权；快手需资质认证与接口权限审核。
   两条路线均待真实账号 canary。
   2026-11-29 复读抖音《发布能力使用规范》：面向用户自己投稿的 SDK / H5 投稿能力也只对注册满
   1 年且注册资本 ≥ 50 万的企业开放（个体工商户不开放），且只能把内容传到抖音编辑页、由用户
   手动点发布——个人拿不到，有企业主体也做不了无人值守发布。
   微信公众号另有默认关闭的官方 API 适配器。TikTok 国际版通过官方 API 交付草稿，由用户确认投稿。

### Wave 2：有限场景 Adapter

- `xhs-cli` 或本机 `xiaohongshu-mcp` 只作为默认关闭的图文 canary，先补严格 readback。
- `ghostwriter-cli` 只建公众号草稿，状态命名必须是 `draft`。
- TikTok 优先官方 Content Posting API，不追逐无 ID 的浏览器 CLI。

### 保留 fallback

视频号和当前小红书视频继续由 SAU/浏览器路径承接。抖音、快手、B 站的官方 API / CLI 适配器都已接入但默认
关闭：对应 flag 开启后它们排在 SAU 之前，关闭时这三个平台仍只有 SAU。兼容路径只有补齐版本锁定、
结构化 post identity 和真实 canary 后，才有资格从 fallback 升到主链路。

## 上游协作清单

知乎 CLI 的正式转型依赖以下 agent contract：

- write 命令 `--json`，无 ID 必须非零或返回 `state=unknown`；
- `--content-file`/stdin + `--format html`，避免正文进 argv 和非法 `<p>` 嵌套；
- `--config-dir`，不再依赖伪造 HOME；
- 发布后本人文章 readback 和可选 idempotency key。

B 站的官方 Open Platform 只对企业主体开放（见上文第 3 条），所以这里没有“以官方稿件
ID/查询/webhook 为准”的主路线可走；个人账号发 B 站请走创作中心网页手动投稿。
若将来有企业主体再接入官方 API，应以它返回的 `resource_id`（BV 号）为准。若继续使用
`biliup` fallback，
仍需把 aid/bvid 原样暴露到 CLI JSON。SAU 当前 main 虽已出现 MIT 标识，生产仍必须固定审计版本、
禁用运行时下载/更新，并补统一发布回执。

## 已接入 CLI 的运行边界

- **知乎**：只有精确成功 marker 与数字文章 URL 一致才确认；账号独立
  HOME，二维码登录只能通过显式终端命令 `ai-ops zhihu-login <account_id>` 发生。
  登录与 worker 发布共用账号操作锁，避免同时读写同一 profile。在线验证成功后命令会输出
  `zhihu:id:<whoami.id>`；operator 必须向 `PATCH /accounts/<account_id>` 提交
  `{"external_account_id":"zhihu:id:<whoami.id>"}`，服务将其写入 Account.profile，命令本身不会写数据库。Agent exact 计划会公开并绑定
  这个稳定身份，写入前再次执行 `whoami` 比对；缺失或不一致时在 article 子进程启动前失败。
  若 matching marker/URL 已出现但进程随后非零，任务保持 unknown/non-retryable，同时把候选
  post ID/URL 留给人工 reconciliation，不把它升级为 SUCCESS。
  `POST /accounts/{id}/login` 在 CLI 为首选时只验证该 HOME 的既有登录态，不会显示二维码，
  也不会自动改走 Playwright 登录。
- **控制面回执**：worker 在进入外部写之前为 job 持久化 operation ID；CLI 在返回前、worker 在
  数据库 finalize 前都会把 post identity 与脱敏状态原子写入私有 sidecar。正常落库后删除；若
  publisher 在 accepted/deployed 后撞上 worker 外层 timeout，会先按精确 job/operation 恢复
  commit、URL 和单调状态，数据库提交后才删除 sidecar；进程崩溃或 finalize 失败则由 stale
  reconciliation 恢复，并保持禁止重发。正文、stdout、cookie、OAuth token 和任意未列入白名单的
  raw 字段不会进入 sidecar。
- **YouTube**：每个账号的 `client_secrets.json`/`request.token` 放在权限
  `0700/0600` 的隔离目录；正文元数据写入临时 `0600` JSON，不进 argv。token 内容不进 argv，
  但 `request.token` 的文件路径会作为 `-cache=...` 参数传给子进程。合法回执中的 video ID 与
  请求 privacy 一致时确认成功，即使进程随后非零或超时也不重传；privacy 不一致时记录
  `effect_applied` 并转人工对账；无回执且进程已启动时进入 unknown。该路径当前只用于 legacy
  canary；由于缺少可审计的只读 channel identity，Agent exact renderer 已暂停。
- **GitHub Pages**：dry-run 明确 `effect_applied=false`；图片只能来自
  `GITHUB_PAGES_ASSET_ROOT`，拒绝隐藏文件、符号链接、越界和伪造扩展名，并受单张/总大小
  上限约束。live 的 clean/write/build/commit/push 全程持有跨进程仓库锁，commit 路径集合
  必须与本任务完全相等；commit tree 中每个 blob/mode 还必须与写入时密封的批准字节一致。写前要求
  本地 HEAD 与目标 remote branch HEAD 完全一致，push 使用该预检 SHA 的 exact force-with-lease、
  固定预检时捕获的无凭证 github.com URL；transport 用每命令一次性随机 alias 映射一次到批准目标，
  并禁用 Git hooks、implicit tag/submodule/signed/push-option 扩展，阻止并发历史夹带、remote
  重写和额外 ref 副作用。文章/图片创建、失败清理和 rollback 使用仓库根 dirfd 下逐级 no-follow
  能力，父目录竞态不会重定向到仓库外。`GITHUB_PAGES_GH_VERIFY_ENABLED=false` 时，push 后的 remote SHA 仍只是
  `accepted` source receipt。显式启用时，固定 `gh api` 按该 SHA 查询
  [Pages deployment](https://docs.github.com/en/rest/pages/pages)，只有 `succeed` 才记 `deployed`；
  随后目标 URL 返回 HTTP 200、HTML 且包含本轮 marker 才记 `verified`。部署或 readback 在 push
  后无法确认时保留副作用/unknown 语义，禁止盲目重推。commit 产生前的 build/add/commit 失败只会在 HEAD、index 和
  本轮文件指纹仍可证明安全时精确回滚本轮路径；发现用户并发改动就停止自动恢复。
  `gh` 契约固定为自报 2.97.0；运行时从同一已打开来源复制并核对 SHA-256，只执行本轮私有只读副本，
  版本探针不接收 token，
  只有精确白名单 `gh api` argv 才注入项目专用 `GITHUB_PAGES_GH_TOKEN`。子进程关闭 telemetry/update、
  隔离 HOME/XDG，且不继承 ambient token/proxy/自定义 CA；token、API body 和公网响应正文都不进入回执。
  首版自动 readback 还要求 workflow publishing source、`https_enforced=true`，并把目标限制在仓库
  owner 对应的 `https://<owner>.github.io` origin；不跟随 redirect。自定义域名在补齐 DNS/TLS/
  重绑定风险 canary 前只能人工核验，不能记为自动 `verified`。

指标回采绑定实际完成 fallback 链的 `publisher_kind`。只有同 kind 且显式声明支持 metrics 的
adapter 才能采集；CLI 没有真实 collector 时返回 `skipped`，不能用全 0 污染热度或账号健康。

这些 CLI 的独立 HOME、OAuth/token 和 cookie/profile 文件不在数据库 Fernet 加密边界内；
必须依靠 `0700/0600` 权限、专用主机账号和备份策略保护。
