# ai-ops-auto

**Agent-native, self-hosted, China-first Creator Ops Control Plane.**

`ai-ops-auto` 不是另一个通用 AI 智能体。它让 Codex、Claude、OpenClaw 或你自己的
Agent 能在一个有持久状态、审核状态流、账号策略和执行留痕的运行面上管理内容运营。

> 当前状态：**Alpha**。控制面、数据模型和适配器已有实现，但目前没有任何平台被标记为
> Stable。真实平台能力以 [平台能力矩阵](docs/platform-capabilities.md) 为唯一信源。

## 既然已经有 Codex，为什么还需要它？

Codex 是大脑，不应该同时充当你的长期任务数据库、发布审批系统和账号策略引擎。

| 层 | 职责 |
|---|---|
| Codex / 其他 Agent | 选题、生成、计划、复盘和异常诊断 |
| `ai-ops-auto` | 保存内容与任务状态，维护审核状态、限流、查重、排程、重试和留痕 |
| Publisher / 外部工具 | 把标准化内容翻译成具体平台操作 |
| 人 | 通过组织权限边界授权不可逆操作，处理登录、风控与最终责任 |

Agent contract v1 已把 Agent 与审批者拆成独立 Bearer principal，并用作用域、内容/目标/排期摘要、
幂等账本和数据库唯一约束强制“先计划、再由独立 human principal 审批、最后排程”。旧的
`X-API-Key` 路由仍是全权限管理兼容面，不能交给 Agent。`human` 是可验证的独立凭证身份；要证明
真人实际参与，仍需把该凭证托管在 Agent 无法访问的 SSO、审批系统或硬件密钥边界。

偶尔发一条内容时，直接让 Codex 调一个上传脚本就够了。当任务变成多平台、多账号、
定时发布、审核、失败恢复和指标回流时，这个项目才有价值。

## 工作台与数字员工：7 张 SOP 架构图

这套流程面向小团队的日常内容运营：成员各自经营账号，共用工作台、数字员工和 SOP，不绑定某一个公众号的定位。网盘、模型、出图和剪辑优先接现成产品；`ai-ops-auto` 保存内容、任务、审批、账号策略和执行记录。

> **以下是目标架构理解稿，不是已交付能力清单。** 每张图下方说明当前边界；现有实现见「现在已有什么」，真实平台可用性仍以 [平台能力矩阵](docs/platform-capabilities.md) 为准。自主制作不等于自主发布，v1 发布仍要求独立人工审批。

### 1. 总览：整个体系怎么接起来

```mermaid
flowchart TB
    A["账号负责人 / 协作者<br/>提想法、给素材、定目标"] --> B["统一工作台<br/>看进度、看成品、提修改、处理异常"]
    B <--> C["数字员工团队<br/>选题、写作、设计、剪辑、运营"]
    D["SOP 库<br/>步骤、质量标准、授权范围"] --> C
    E["共享资产<br/>素材、参考作品、账号定位、风格"] <--> C
    C --> F["现成工具<br/>模型 / 网盘 / 出图 / 剪辑"]
    C <--> G["内容运营中台 ai-ops-auto<br/>内容、任务、账号、审批、排期、执行记录"]
    F --> G
    G --> H["经授权的账号矩阵<br/>公众号 / 小红书 / 知乎 / 视频平台"]
    H --> I["真实数据与用户反馈"]
    I --> C
    G --> B
```

数字员工负责执行 SOP，中台保存过程和结果，工作台提供预览、修改和异常处理入口。现有控制面与工具边界见 [架构设计](docs/architecture.md) 和 [外部工具边界](docs/external-tools.md)；图中的完整员工团队与共享资产协作是目标设计。

### 2. 热点选题 SOP：没有题目时，系统主动找

```mermaid
flowchart TB
    A["订阅新闻 / 行业信息"] --> B["选题员工<br/>去重、核对来源"]
    B --> C["结合账号定位<br/>内容系列、已有内容、参考库"]
    C --> D["提出选题<br/>为什么写、给谁看、有什么观点"]
    D --> E{"按配置的自主范围<br/>制作前是否需要确认"}
    E -- 需要 --> F["账号负责人选题"]
    E -- 不需要：目标能力 --> G["进入制作"]
    F -- 同意 --> G
    F -- 跳过 --> H["记录原因<br/>减少重复推荐"]
    G --> I["核事实、补实测<br/>产出有证据的母稿"]
    I --> J["交给一稿多用 SOP"]
```

当前 [科技新闻订阅与出稿 SOP](docs/tech-news-sop.md) 仍要求逐条确认选题；按自主范围直接进入制作是目标能力，不改变发布审批要求。两小时是从来源发布时间到可审稿件的运营预算，不是时效保证。

### 3. 一稿多用 SOP：一个观点，产出多种内容

```mermaid
flowchart TB
    A["输入<br/>现成文章 / 观点 / 实测记录 / 热点母稿"] --> B["整理核心观点与证据"]
    R["参考库与账号风格<br/>喜欢的文章、图卡、视频"] --> B
    B --> C["内容方案<br/>各平台讲什么、用什么形式"]
    C --> D["公众号 / 知乎<br/>长文、封面、配图"]
    C --> E["小红书<br/>图卡、短文、标题"]
    C --> F["视频号 / 抖音 / B站<br/>脚本、分镜、配音、剪辑"]
    D --> G{"质量检查<br/>事实对吗、好看吗、符合账号风格吗"}
    E --> G
    F --> G
    G -- 不合格 --> H["带具体问题返工"]
    H --> C
    G -- 合格 --> I["平台成品包<br/>可预览、可修改、可下载"]
    I --> J["交给统一发布 SOP"]
```

验收不止于生成文件，还要看事实、画面与账号风格。新闻母稿、多平台草稿和视频制作已有实现。负责人可手动为出稿选择参考并比较稿件版本。跨形式的返工反馈流程仍属于目标设计。见 [参考库](docs/reference-library.md) 和 [编辑路线](docs/editorial-line.md)。

### 4. 拍摄素材 SOP：日常照片、视频变成作品

```mermaid
flowchart TB
    A["手机拍照片 / 视频"] --> B["自动同步现成网盘<br/>例如百度网盘"]
    B --> C["连接器读取获授权的新增素材<br/>CLI / MCP 能力待核验"]
    C --> D["素材员工<br/>识别、分类、去重、转写"]
    D --> E["可检索素材库<br/>日期、事件、主题、使用记录"]
    E --> F["剪辑员工<br/>挑片段、组织故事、出剪辑方案"]
    F --> G["调用现成剪辑工具<br/>字幕、配音、配乐、画幅"]
    G --> H{"预览是否满意"}
    H -- 修改意见 --> F
    H -- 满意 --> I["当天 Vlog / 专题短片"]
    I --> J["交给统一发布 SOP"]
```

这是目标流程，尚不能据此认定网盘同步、CLI/MCP 连接器和自动分类已接通。拍摄素材与文章是两个制作入口，共用素材库、剪辑能力和发布流程；不重新开发网盘，使用素材前核对授权与隐私。

### 5. 统一发布 SOP：不同内容、不同账号走同一条路

```mermaid
flowchart TB
    A["已完成的内容包"] --> B["选择平台、账号、发布时间"]
    B --> C["发布前检查<br/>素材完整、账号有效、平台格式、是否重复"]
    C --> D{"是否有满足 v1 契约的<br/>已启用发布通道"}
    D -- 没有 --> M["停止自动发布<br/>可另行导出投稿包，交人工核对与发布"]
    D -- 有 --> E["冻结内容与发布计划<br/>绑定账号、素材、适配器和最终内容摘要"]
    E --> F["独立人工审阅并审批<br/>Agent 不能批准自己"]
    F -- 修改 --> B
    F -- 通过 --> G["幂等排期与执行"]
    G --> H{"执行前重新校验<br/>是否与审批内容一致"}
    H -- 不一致 --> N["停止执行并要求重新审阅<br/>不静默切换适配器"]
    N --> B
    H -- 一致 --> I["调用审批绑定的发布通道<br/>API / CLI / 受控浏览器取决于准入能力"]
    I --> J["核对平台结果<br/>保存链接、状态、失败原因"]
    J --> K["更新工作台<br/>确认发布成功后接入指标采集"]
```

图中发布通道表示目标接入形式，不表示三种通道在 v1 下均已可用；当前准入条件见 [Agent contract v1](docs/agent-contract.md) 和 [发布 SOP](docs/publishing-sop.md)。自动路径不满足契约时必须停止，人工投稿是独立操作，不是绕过审批的自动降级。上传、草稿入库、提交审核和公开发布必须分开记录。

### 6. 运营复盘 SOP：发完之后，继续管账号和社群

```mermaid
flowchart TB
    A["已发布内容"] --> B["采集真实表现<br/>已接通渠道的 1h / 24h / 7d 数据"]
    A --> C["收集评论、提问、社群反馈"]
    C --> D["运营员工<br/>整理问题、拟回复、提出社群内容"]
    D --> E["按授权回复或转人工"]
    B --> F["复盘员工<br/>同账号、同平台、同观察窗口比较"]
    C --> F
    F --> G["提出下次实验<br/>选题、标题、形式、发布时间"]
    G --> H["更新选题与制作规则"]
    H --> I["下一轮内容生产"]
    F --> J["工作台展示<br/>有效结论与缺失数据"]
```

持久化指标任务已有实现，实际数据依赖真实帖子身份和已接通的采集器，缺失不能当作零。评论采集、社群回复与实验自动反馈是目标能力；账号协作只面向真实身份及获授权的运营，不包含刷量或伪装用户。采集规则见 [指标反馈 SOP](docs/metrics-feedback-sop.md)。

### 7. 数字员工协作 SOP：不需要一直盯着派活

```mermaid
flowchart TB
    A["一句话 / 定时触发 / 新素材 / 新反馈"] --> B["负责该 SOP 的数字员工"]
    B --> C["明确目标、产物、预算、授权范围与完成标准"]
    C --> D["拆分工作<br/>选择员工和现成工具"]
    D --> E["执行并保存进度"]
    E --> F{"是否遇到阻塞"}
    F -- 可自行处理且未超预算 --> E
    F -- 缺权限或需人决策 --> G["保存现场<br/>汇总成一个明确问题"]
    G --> H["收到答复后继续"]
    H --> E
    F -- 无阻塞 --> I{"产物是否达标"}
    I -- 不达标且未超预算 --> E
    I -- 超预算或反复失败 --> G
    I -- 达标 --> J["交付成品、归档结果"]
    J --> K["按规则释放执行资源<br/>保留任务记录与资产"]
```

这是跨 SOP 的目标协作方式，任务拆分、员工调度与资源释放不应写死在某个内容生成器里。Orca、Multica 等外部协作工具可作为接入选择，具体能力需单独验证；本图不代表 `ai-ops-auto` 已实现通用多 Agent 调度或无人值守运行。

## 现在已有什么

- 订阅指定科技新闻源，在 Orca 会话逐条同意后，用本机 Pi 生成公众号、知乎、小红书和讲解视频草稿。见[科技新闻订阅与出稿 SOP](docs/tech-news-sop.md)。

- Topic → Article / Asset → Review → PublishJob → Metrics 的领域模型，以及固定
  1h/24h/7d 窗口的持久化指标任务账本。
- 内容入库、审核状态流、按账号分发、历史回填和服务端运营界面。
- 数据库凭证字段的 Fernet 加密、账号健康、限流、内容查重与 Publisher Registry / fallback；
  外部 CLI/浏览器的 profile、cookie 和 OAuth 文件仍由部署机文件权限保护。
- API 与唯一 APScheduler worker 分进程，以持久化 `PublishJob` 和 `MetricsCollectionTask`
  为任务真相；当前**不支持 Celery**。
- 版本化 Agent Python/HTTP/CLI 契约：内容暂存、精确发布计划、独立审批、幂等排程、任务状态、
  手动指标采集和结构化复盘；本地 `ai-ops-mcp` stdio bridge 把其中 7 个 Agent 操作复用为
  MCP tools，同时排除 3 个 human-only 审批操作。详见 [Agent contract v1](docs/agent-contract.md)
  和 [MCP Agent bridge](docs/mcp.md)。
- 发布成功会持久化固定 1h/24h/7d 指标任务；worker 通过数据库扫描、带 fencing 的到期 lease、
  有界重试和窗口截止时间恢复执行。每个任务最多绑定一份 `scheduled` 指标快照，新的 24h 任务用
  自己精确绑定的快照做当次健康判断；没有真实 post identity/collector 时仍不会伪造数据。
- v1 计划把 Publisher kind、renderer identity/contract/adapter version 和无宿主路径的最终平台
  payload projection 及其摘要一起交给 human review；worker 执行前重算，不允许切换到另一
  Publisher。core 内建路径中只有显式启用、且配置了稳定公开账号身份的知乎 CLI 具备 exact
  renderer；通过 SDK 校验的受信任插件也可声明 namespaced exact renderer，但不会因此获得 Stable
  评级或绕过审批；
  YouTube CLI 因缺少可审计的只读频道身份探针，仅保留 legacy canary。其他平台在 v1 计划阶段
  fail closed；这不代表知乎已经 Stable。
- Agent 素材只从显式 import root 入库，经大小门禁和 SHA-256 校验原子复制到持久 vault；发布计划保存
  不可变内容快照。独立 human 可通过 `approval:read` 下载并校验该审批绑定的精确素材字节，API 不暴露
  宿主路径；文件后缀和单文件/总量上限也在契约里受控。下载端在同一已验证文件句柄上流式
  返回、拒绝 Range；排程与 worker 会再次校验素材。
- social-auto-upload、Playwright 平台适配器、MoneyPrinterTurbo、FunClip 等外部工具接口。
- Publisher Plugin SDK v1：第三方适配器通过版本化 Python entry point 接入，默认零加载；
  `plugins list` 只读元数据，`plugins doctor` 只验证人工 allowlist 的受信任代码。详见
  [插件开发与部署](docs/publisher-plugins.md)。
- GitHub Pages live 路径把 source branch receipt、Pages deployment 和公网 marker readback 分为
  `accepted` / `deployed` / `verified`；后两层依赖默认关闭、固定版本的 `gh api` 验证。当前只有
  离线契约测试，没有真实 Pages canary，仍属 Experimental。
- 单元测试与 mock 集成证据。这些不等于当前平台 UI 上的真实发布证据。

目前还不是：分布式队列、无人值守 SaaS、官方平台 API 聚合层，或远程托管/多租户 MCP 服务。

## 五分钟离线价值演示

先做只读环境诊断，再跑一条完整的合成链路：

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
ai-ops init-db
ai-ops doctor
ai-ops demo
```

如果在 `init-db` 前先运行 `doctor`，它会以只读 FAIL 报告未初始化的 SQLite，但不会
替你创建文件或修改数据。执行 `init-db` 后复检即可。

“SYNTHETIC — NO EXTERNAL ACTION” 是这条链路的强制边界。`ai-ops demo` 使用隔离的
SQLite、Fake Publisher 和 Fake Metrics，按顺序验证入库、审核、dry-run 计划、持久任务、
合成发布、合成指标和最终复核。它不需要、不使用、也不会发送平台凭证，不访问真实平台，外部调用数为 0；
默认的临时数据会在结束后清理。可用 `--json` 获取 Agent 可验证的结果。

若要继续运行 API/UI 和 worker，再补齐账号凭证加密密钥和 legacy 管理 API key：

```bash
ai-ops gen-fernet-key
python -c "import secrets; print(secrets.token_urlsafe(32))"
# 将两个输出分别手工填入 .env 的 FERNET_KEY 和 API_KEY；
# 保持 LEGACY_DEV_AUTH_BYPASS=false、AUTO_PUBLISH_ENABLED=false

ai-ops serve
```

在第二个终端启动唯一调度 worker（默认不真发布）：

```bash
ai-ops worker
```

在第三个终端验证本地控制面：

```bash
curl -fsS http://127.0.0.1:8000/health
API_KEY='<与 .env 相同的管理 key>' bash scripts/seed_demo.sh
```

打开 <http://127.0.0.1:8000/ui>。`seed_demo.sh` 只是旧的 UI 占位数据脚本，不是价值链路或
发布成功证据。种子数据只写本地数据库；
`AUTO_PUBLISH_ENABLED=false` 会阻止后台扫描器自动真发布，但不会停止已成功发布内容的到期指标读取
或账号健康检查；两者仍可能访问外部平台。要停止全部 worker 侧平台访问，请停止 worker。

完整步骤、前端开发和真平台启用前检查见 [Getting Started](docs/getting-started.md)。

## 安全默认

- `AUTO_PUBLISH_ENABLED=false`：后台调度不会自动真发布，但到期指标读取和账号健康检查仍可能访问外部平台。
- 该开关不禁用显式管理操作；持有管理 `API_KEY` 的调用方仍可调用 `/jobs/{id}/run` 等有副作用端点。
- `/v1` 使用独立 Bearer principal 和最小 scope，永不继承空 `API_KEY` 的开发放行；
  `approval:read` / `approval:decide` 只能配置给 `type=human`，审批者必须回传实际审阅的
  `expected_plan_digest`，请求者/计划创建者不能自签。`approval:read` 同时允许读取审批包和下载其中的
  原始素材，必须按敏感数据权限隔离。
- v1 发布计划必须找到可生成稳定、无路径 payload projection 的 exact renderer；当前只允许
  知乎 CLI `0.2.4`，并把 `whoami.id` 的规范化公开身份纳入审批目标和 plan digest。无渲染器、
  账号身份、版本或 payload 摘要漂移、或素材规则不匹配均 fail closed，exact job 不走
  Publisher fallback。YouTube CLI `v1.25.5` 当前仅用于 legacy canary。
- 旧 `X-API-Key` 仍是全权限 break-glass/兼容入口，不能发给 Agent 或与 Bearer token 复用；生产及
  任何网络暴露环境必须设置独立强随机值，并限制在 TLS/操作员访问边界内。
- GitHub Pages 默认 `GITHUB_PAGES_DRY_RUN=true` 且 `GITHUB_PAGES_GH_VERIFY_ENABLED=false`；
  未启用验证时，remote source SHA 只算 `accepted`。验证使用项目专用最小 Pages:read token，
  不继承 ambient `GH_TOKEN/GITHUB_TOKEN`，也不把 token 或响应正文写入回执；首版自动 readback
  只允许 workflow Pages、enforced HTTPS 和 owner 对应的 `<owner>.github.io`，自定义域名需人工 canary。
  live push 固定预检时解析出的无凭证 github.com URL，以一次性 transport alias、exact lease、禁用
  隐式 tag/submodule/push-option 与 Git hooks、dirfd/no-follow 文件能力和 commit-tree blob 指纹校验，
  阻止 remote 重写、目录 symlink 竞态、额外 ref、并发历史夹带和 build/add 内容篡改。
- 知乎/YouTube/B 站 bilitool CLI canary、抖音/快手开放平台官方视频发布 API adapter
  （`DOUYIN_OPEN_API_ENABLED` / `KUAISHOU_OPEN_API_ENABLED`）、微信公众号官方 API adapter
  （`WECHAT_MP_API_PUBLISHER_ENABLED`）与百家号/搜狐号 Stub 默认不进入真实写主链路；
  四者的准入条件与验收见 [Publishing SOP](docs/publishing-sop.md)。
  抖音/快手/微信三者均未经真实账号 canary；B 站 bilitool 路径做过一次真实账号 canary
  （2026-11-28）：登录、健康检查与上传成功，发布被平台以 code `21590` 拒绝，当前不可用于真发。
  B 站官方 Open Platform 也不可用：个人开发者暂未开放入驻，稿件接口需企业主体，故不实现。
  个人账号发 B 站请走创作中心网页手动投稿。
- `PUBLISHER_PLUGIN_ALLOWLIST=[]`：未授权的第三方 entry point 不会被 import；非空 allowlist
  等同于同进程代码执行授权，不是沙箱。
- 开源配置不包含内网端点、个人路径、固定通知群或任何凭证。
- 对外网络暴露 API/UI 前还必须配置反向代理 TLS、请求限制和网络访问策略。
- 真实发布是外部副作用；先用测试账号、最小配额和单平台验证。

安全问题请按 [SECURITY.md](SECURITY.md) 私密报告，不要在公开 Issue 中粘贴 cookie、token 或日志中的凭证。

## 架构边界

```text
Codex / Claude / OpenClaw / custom agent
                    |
            CLI / API / stdio MCP
                    v
        ai-ops-auto control plane
   content state | approval | policy | jobs | audit
                    |
             versioned adapters
                    v
       platform APIs / browser tools / SAU
                    |
                 metrics
                    +------> agent review
```

项目自己不重写平台签名、反爬或视频编码引擎。详见 [架构设计](docs/architecture.md) 和
[外部工具边界](docs/external-tools.md)。平台 CLI 的逐项审计和迁移次序见
[CLI Adapter 选型](docs/cli-adapters.md)。

## 项目方向

1. **Trustworthy alpha**：原子 claim、持久恢复、失败关闭、安全鉴权与开源治理已在
   2026-08-11 的 `main@16eccb5` 通过六个 CI jobs 验收。
2. **Five-minute value**：`doctor` / `demo` / Fake Publisher/Fake Metrics 的离线 tranche 已交付；
   独立身份、最小 scope 和不可自签审批已进入 v1 契约；首个 Stable 中国平台与
   真实 canary 仍在进行中；GitHub Pages 已有默认关闭的离线
   `accepted/deployed/verified` 契约纵切，但尚未获得真站 evidence。
3. **Agent-native contract**：Python/HTTP/CLI 的十操作 v1 纵切、Agent-only 七工具 stdio MCP
   bridge、知乎 CLI 的目标账号/exact renderer 绑定，以及可恢复的 1h/24h/7d 数据库指标任务已经
   落地；YouTube exact 等待只读频道身份探针，下一步补审批 SSO/组织身份和调用质量基线。平台侧
   继续优先复用能返回 post identity 的版本化 CLI/API，浏览器自动化作为受控 fallback。
4. **Evidence moat**：Publisher Plugin SDK v1 与兼容性 manifest 已落地；下一步是官方 API
   插件、平台 canary、跨平台指标归一化和实验追踪。

详细里程碑与成功指标见 [Roadmap](docs/roadmap.md)。

## 开发与贡献

```bash
bash scripts/verify.sh
```

`verify.sh` 把测试、lint、前端构建（仓库包含前端时）和 Python 打包作为必过门禁；未安装的
真实平台外部工具只列为警告。
贡献规范见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## License

[Apache License 2.0](LICENSE)

### 个人 IM 与归档边界

工作台的「IM 发送」和 `ai-ops im send` 发送作者主动确认的文字。语料先落到本机 `DATA_DIR/personal-profile/`，随后调用已授权的官方通道。发送凭证、未配置、未获授权、失败和结果未知均可区分，未知结果不会触发自动重发。

作者主动收藏继续使用飞书「基建素材助手」。归档只保存原始来源与标签。统一入口还可接收经过鉴权的专用助手事件。支持的数据限于作者自有或明确授权的条目，禁止读取个人微信、全量聊天、第三方群成员对话和通话。接入与验收见 [个人 IM 与画像](docs/personal-im-profile.md)。
