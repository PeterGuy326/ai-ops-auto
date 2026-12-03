# 平台能力矩阵

这是对外能力状态的唯一信源。代码里存在 Publisher 类或 mock 测试，不代表当前平台 UI 上能稳定真发。

## 成熟度定义

| 等级 | 入选条件 |
|---|---|
| **Stable** | 有可重复的真实登录、发布和结果校验；锁定上游版本；最近 30 天有 canary；失败语义与运维文档齐全 |
| **Beta** | 有脱敏、可复核的真实发布 evidence card 和自动化契约测试，但验证已超过 30 天或指标/运维仍不完整 |
| **Experimental** | 适配器或外部工具集成已存在，有 mock/dry-run 或历史描述，但没有满足 Beta 条件的真平台 evidence card |
| **Stub** | 部分实现、占位 selector 或首次真发待校准；不应用于真实运营 |

**当前 Stable 平台：无。**
**当前 Beta 平台：无。** 仓库里的历史真发描述缺少可独立复核的 evidence card，补齐前统一按
Experimental 对外呈现。例外是 B 站：两条路径都已确认不可真发（见该行），按 Stub 呈现。

## 发布与指标

| 平台 | 成熟度 | 实现 | 已有自动化证据 | 指标回流 | Last evidence note |
|---|---|---|---|---|---|
| 小红书 | **Experimental** | SAU + XhsSkills；Camoufox 可选；浏览器 RPA 视频 publisher（`browser_video`，默认关闭 `BROWSER_VIDEO_PUBLISHER_ENABLED`，选择器未真机校准） | Registry/fallback/unknown 契约；CLI exit 0 或浏览器 success toast 无严格公开 note ID/URL 均不算 SUCCESS；历史真发描述无完整 evidence card | 未实现平台级采集 | 2026-05-17（历史描述；本次未复测） |
| 头条号 | **Experimental** | Playwright 图文发布。精确送审由 `TOUTIAO_EXACT_PUBLISH_ENABLED` 开启，默认关闭 | 离线覆盖全文、账号与时间绑定，以及本次提交响应 ID 和回读 ID 的核对 | 按回执 ID 精确匹配。后台缺少计数时保留缺失原因 | 2026-11-30 离线回归。真人账号的发布、公开状态与指标待验收 |
| 知乎 | **Experimental** | 社区 `pyzhihu-cli==0.2.4` gated canary + Playwright fallback | 固定 commit 源码审计；fake CLI/结果不确定/fallback/超时契约；历史真发描述待补证 | 已实现代码路径，仅有 mock 契约证据 | CLI：2026-08-11 E2 源码复核；真发未复测 |
| 抖音 | **Experimental** | 官方开放平台视频发布 API（`douyin_open_api`，默认关闭 `DOUYIN_OPEN_API_ENABLED`）优先；浏览器 RPA 视频 publisher（`browser_video`，默认关闭，选择器未真机校准）；social-auto-upload wrapper 作 fallback | wrapper/unknown/mock 契约；官方 API 的分片上传/发布/unknown/令牌轮换离线契约测试；未经真实账号 canary | 官方按回执 item_id 读取授权作品汇总，平台隔日刷新；可手动查看 | API：2026-11-28 官方文档审计 + 离线契约；未调用 |
| B 站 | **Stub**（不可真发） | `bilitool==0.1.3` CLI canary（默认关闭 `BILITOOL_ENABLED`）被平台拒绝；SAU wrapper 作 fallback，从未用真实账号验证，同样是第三方投稿自动化，不能假定不受同样限制。官方 Open Platform 稿件 API 仅对企业主体开放，不实现 | wrapper/unknown/mock 契约；bilitool 0.1.3 固定版本源码审计；fake CLI/bvid 回执/unknown/平台拒绝契约；真实账号 canary 登录、健康检查、上传成功，发布被平台以 code `21590` 拒绝，未产生稿件。官方 Open Platform 2026-11-29 读完全部文档：「暂未开通个人开发者的申请入驻」，稿件接口全部为 `ARC_BASE`，需企业主体 + 应用申请权限。另有浏览器 RPA 视频 publisher（`browser_video`，默认关闭）：真实 Chrome + 个人扫码会话填表投稿，以 `/x/vu/web/add` 响应里的 bvid 为成功边界，选择器待真机探测校准，未经 canary | 浏览器 RPA：未实现指标回流；bilitool 路径以 stderr 的 bvid 回执为成功边界，退出码不作数；平台明确拒绝记为确定失败（不重试），非零退出/traceback/超时仍记 unknown | CLI：2026-11-28 源码审计 + 离线契约 + 真实账号 canary（发布被拒 `21590`）；官方 API：2026-11-29 完整文档审计，未调用（无企业主体，拿不到 client_id） |
| 快手 | **Experimental** | 官方开放平台视频发布 API（`kuaishou_open_api`，默认关闭 `KUAISHOU_OPEN_API_ENABLED`）优先；SAU wrapper 作 fallback | wrapper/unknown/mock 契约；官方 API 的 start_upload/分片上传/publish/unknown/一次性 refresh_token 轮换离线契约测试；未经真实账号 canary | 官方按 photo_id 读取播放、点赞和评论，分享未提供 | API：2026-11-28 官方文档审计 + 离线契约；未调用。2026-11-29 复读入驻文档：只接受企业 / 个体工商户 / 事业单位等有证照的主体，没有个人主体；`photo/publish` 是服务端直接发布，不需用户手动确认 |
| 视频号 | **Experimental** | social-auto-upload HTTP wrapper；浏览器 RPA 视频 publisher（`browser_video`，默认关闭，选择器未真机校准）。官方路径不实现：视频号没有对外开放的内容发布接口（见该行） | wrapper/mock 契约；HTTP 能力受上游约束。2026-11-29 读官方文档：视频号文档专区 `/doc/channels/` 是视频号小店与本地生活商家的电商接口（商品、订单、直播数据、留资、橱窗），第三方平台可申请的视频号权限集只有 4 个（留资组件管理、留资服务直播数据、达人数据、商品橱窗管理），没有内容发布；全部文档未提个人主体，入驻类目是商家/服务商 | 本人从视频号助手核对后录入，保存作品 ID、查看时间和依据 | 官方文档审计 2026-11-29，未调用；SAU 路径无真发证据 |
| TikTok | **Experimental（草稿交付）** | 视频成品页注册官方收件箱上传，开关 TIKTOK_INBOX_UPLOAD_ENABLED，默认关闭。收件人在 TikTok 确认投稿 | 离线验证用户身份、分片回执、同稿幂等与传输状态。真实账号待验 | 传输编号仅用于查询草稿交付，公开作品可从创作者后台核对 | 2026-11-30 核对[官方内容分享指南](https://developers.tiktok.com/docs/en/content-sharing-guidelines) |
| YouTube | **Experimental** | `youtubeuploader v1.25.5` gated canary；无 SAU fallback | 固定 tag 源码审计；fake CLI/OAuth 隔离/receipt/partial/unknown 契约 | 按 video ID 调用官方 videos.list，保存可见计数，分享未提供 | CLI：2026-08-10 E2 源码审计；真发未测 |
| GitHub Pages / 静态站点 | **Experimental** | Hexo + 固定 `pnpm|npx`/git argv；default-off `gh 2.97.0` Pages 验证 | dry-run 无副作用；受控图片/仓库锁/remote baseline；source SHA `accepted`、精确 commit deployment `deployed`、公网 marker `verified` 的离线契约；无真站验证 | 未实现 | 2026-08-11 离线契约；未连真实 remote/Pages |
| 微信公众号 | **Stub** | persistent-context draft-only publisher；官方草稿/发布 API adapter（`wechat_mp_api`，默认关闭 `WECHAT_MP_API_PUBLISHER_ENABLED`） | 受控替身验证 9 张配图逐图上传与草稿回读；官方 API 的 token/素材/草稿/发表/有界回查/unknown 契约测试；官方接口受账号类型及权限限制 | 未实现 | 已有真实后台草稿验收记录；本次替身验证回执，官方写入及公开发表待真机核验 |
| 百家号 | **Stub** | default-off Playwright publisher（`BAIJIAHAO_PUBLISHER_ENABLED`） | mock 契约；selector 待首次真发校准 | 代码路径已有，未真平台验证 | — |
| 搜狐号 | **Stub** | default-off Playwright publisher（`SOHUHAO_PUBLISHER_ENABLED`） | mock 契约；selector 待首次真发校准 | 代码路径已有，未真平台验证 | — |

`Last evidence note` 只记录本仓库能找到的最后一次历史声明日期。它不是当前成功承诺，也不代表
该声明已满足下方 evidence card 规则。本次开源收口没有使用真账号复测。

知乎 CLI 当前默认关闭。审计对象是第三方
[`BAIGUANGMEI/zhihu-cli@8e32b99`](https://github.com/BAIGUANGMEI/zhihu-cli/commit/8e32b99e1883eaa0842653993618937a262817b6)，
不是知乎官方工具。0.2.4 写命令没有 JSON/内容文件/idempotency contract；只有返回码为 0、成功
marker 与纯数字文章 URL 三者一致时才确认成功。写子进程启动后的未确认结果会停止 fallback 和
自动重试，要求人工先核验平台。完成专用账号 canary 前不得升级 Beta 或默认开启。

在视频成品页展开「交付 TikTok 草稿」。管理员启用 `TIKTOK_INBOX_UPLOAD_ENABLED` 并在当前项目的 TikTok 账号中配置加密凭证 `tiktok_open_id`、`tiktok_access_token`。应用须获批 `video.upload`，用户授予该权限并授予核对账号所需的 `user.info.basic`。预览成片后勾选目标账号并确认，平台回执至少分为传输处理中、已送达收件箱和创作者完成投稿。传输编号可反复查询，结果未明时页面保留原尝试。该入口仅交付本项目制作的 MP4。[TikTok 上传指南](https://developers.tiktok.com/docs/en/content-posting-api-reference-upload-video) [传输状态](https://developers.tiktok.com/docs/en/content-posting-api-reference-get-video-status) [平台用途说明](https://developers.tiktok.com/docs/en/content-sharing-guidelines)

YouTube CLI 当前也默认关闭。审计对象是
[`porjo/youtubeuploader@v1.25.5`](https://github.com/porjo/youtubeuploader/releases/tag/v1.25.5)。
只有 `-metaJSONout` 中的合法 video ID 才能确认已创建；ID 与请求 privacy 一致时，即使进程
非零/超时也确认该副作用并保留 reconciliation 标记。有 ID 但 privacy 不匹配时保留 post identity、
返回失败并转人工对账；无 ID 而子进程已启动时禁止 fallback/自动重传。上游没有 auth-only 命令，
首次 OAuth 需由人在可信终端预置，可能与第一次 private canary 上传绑定。
专用频道 private canary 前不得升级 Beta 或默认开启。

GitHub Pages 的 `gh` 验证也默认关闭，并固定自报版本契约 2.97.0；运行时从同一已打开来源复制并
核对 SHA-256，只执行本轮私有的只读副本，版本探针本身不接收项目 token。GitHub CLI 没有 Pages
专用子命令；
实现只使用固定 `gh api` argv，先读取站点配置，再按本轮精确 commit SHA 查询 Pages deployment，
最后仅在站点 `public=true` 时，以禁压缩、raw 分块有界 HTTP 请求回读公开页面中的非秘密 marker。
source branch 接受 commit、Pages deployment
成功、公开 URL 可见分别记为 `accepted`、`deployed`、`verified`，不得相互冒充。当前只有 fake CLI/
HTTP 契约测试，没有使用真实 token、remote 或 Pages 站点执行 canary，因此成熟度仍是 Experimental，
也不构成“已经稳定部署”的产品承诺。
自动 `verified` 的首版边界仅覆盖 workflow Pages、enforced HTTPS 和仓库 owner 对应的
`<owner>.github.io` origin；自定义域名仍需人工 canary，不在当前自动回读承诺内。

微信公众号官方 API adapter 只使用文档化接口（`stable_token`、`material/add_material`、
`media/uploadimg`、`draft/add`、`draft/get`、`freepublish/submit`、`freepublish/get`），绝不调用群发（masssend）；
发布（freepublish）会生成公开文章 URL 但不推送粉丝。发布提交发出后结果未知时按
outcome_uncertain 处理，禁止 fallback 与自动重试；appid/secret/access_token 永不进入
日志或回执。当前只有离线契约测试，未使用真实 appid/secret 调用，成熟度保持 Stub；
首次真发须使用专用账号 canary，且发布接口能力受公众号认证资格约束。
[公众号草稿验收、已发表证据与复现实验](wechat-draft-evidence.md)

Publisher Plugin SDK 的 manifest/doctor 只证明 Python 兼容性和自描述一致性，不改变本表成熟度。
插件只有提交精确上游版本、结构化回执/readback 和下面要求的真平台 evidence card，才可能推动
Experimental/Stub 升级。默认优先级是官方 API/CLI，其次是固定版本的社区 CLI/MCP canary，浏览器
自动化继续作为受控 fallback。完整调研见 [CLI Adapter 选型](cli-adapters.md)。

worker 的三类停止条件是成功、已发生副作用、结果未知；只有明确无副作用的确定失败才会 fallback。
迁移后的 CLI/Git 路径以及直接浏览器 Publisher 已在 mock 契约中建模最终写入边界：点击后异常、
无 ID 或 teardown 失败不会触发盲目重试。但 mock 不能证明 selector 与平台服务端行为仍然有效，
所以浏览器路径继续保持 Experimental/Stub，直到有真实 canary evidence card。

## 证据升级规则

把平台从 Experimental/Stub 升级到 Beta，PR 必须附上：

1. 上游工具仓库与精确 commit/tag。
2. OS、浏览器/引擎版本、账号类型和内容类型。
3. 从登录到平台端可见结果的可复现步骤，以及失败路径。
4. 平台 post id/url 或等价服务端证据。不得提交 cookie、token、真实账号信息或截图中的个人数据。
5. 更新本矩阵的 `Last evidence note`、指标能力和已知限制。

Stable 还需要连续 canary、可观测的成功率、幂等/重复发布防护和已发布版本的运维承诺。
