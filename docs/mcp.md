# MCP Agent bridge

`ai-ops-auto` 提供本机 stdio 接入和可选的远程创作入口。下图展示本机运营客户端通过
`AgentContractClient` 调用 `/v1` 的过程。远程创作客户端直接在项目授权范围内使用同一个控制面。

```text
Codex / Claude
      |
      | MCP over stdio
      v
 ai-ops-mcp (stateless bridge)
      |
      | AgentContractClient / Bearer / HTTP
      v
 ai-ops serve (/v1)
      |
      +------> database
      |
      +------> ai-ops worker ------> Publisher / metrics collector
```

个人写稿可在「项目设置 → 连接我的 Agent」创建项目专属连接并复制配置。读稿、建稿和修改建议权限覆盖项目文风、存稿与文件导入。本机 stdio 连接还可直接读取作者指定的 Markdown 和配图。用户可另行授权工作台模型写稿、改稿和公众号发表。运营配置提供下列七项工具。[创作型 MCP 操作](#通过自己的-agent-写稿和改稿)

## 运营工具范围

默认的运营配置暴露下面 7 个 Agent 操作，名称与 Agent contract v1 保持一致。

| MCP tool | 所需 scope | 作用与副作用边界 |
|---|---|---|
| `stage_content` | `content:stage` | 把内容暂存到控制面；写入操作，需要显式幂等键 |
| `plan_publication` | `plan:create` | 绑定精确内容、账号、执行 renderer 和 UTC 时间；写入操作，需要显式幂等键 |
| `request_approval` | `approval:request` | 创建独立人工审批请求；写入操作，需要显式幂等键 |
| `schedule` | `schedule:create` | 为已审批计划创建持久 job；写入操作，需要显式幂等键 |
| `get_job_status` | `job:read` | 读取一个持久 job 的状态 |
| `collect_metrics` | `metrics:collect` | 显式访问对应平台 collector 并写入归一化快照；需要显式幂等键 |
| `review_performance` | `performance:read` | 读取已持久化的表现复盘 |

以下 3 个 human-only 操作**不会出现在 MCP tools/list**：

- `get_approval`
- `download_approval_asset`
- `decide_approval`

它们继续使用独立 human principal 的 HTTP/CLI 环境。不要把 human Bearer token 配进 Codex，
也不要给 MCP bridge 配置 legacy 管理 `API_KEY`。MCP 不提供绕过人工审批的捷径：
`schedule` 仍会重算摘要并验证独立 human decision。

参数继续使用 v1 DTO，而不是一套 MCP 专用模型：

```json
{
  "request": {"schema_version": 1, "content_id": 17, "account_ids": [3]},
  "idempotency_key": "plan-20260812-001"
}
```

上例代表 mutation 的通用 envelope；具体 `request` 字段由对应 v1 request DTO 定义。
`get_job_status` 使用 `{"job_id": 42}`，`review_performance` 使用
`{"request": {"schema_version": 1, "job_ids": [42]}}`。成功结果是对应 v1 response DTO；失败结果
以 `isError` 标记并保留稳定 structured content：

```json
{
  "schema_version": 1,
  "error": {"code": "plan_not_approved", "message": "The publication plan has not been approved"}
}
```

bridge 不返回 HTTP 原始错误正文、Bearer token 或 adapter 任意异常。

## 启动条件

先按 [Getting Started](getting-started.md) 初始化并启动 API：

```bash
ai-ops init-db
ai-ops serve
```

为 Agent 生成独立 token，并在 `AGENT_PRINCIPALS` 中只保存其 SHA-256 verifier：

```bash
ai-ops gen-principal-token
```

具体 principal 配置、scope 和 human token 隔离要求见
[Agent contract v1](agent-contract.md#principals-and-scopes)。MCP bridge 使用下面两个环境变量：

| 变量 | 用途 |
|---|---|
| `AI_OPS_URL` | 控制面 origin，例如 `http://127.0.0.1:8000` |
| `AI_OPS_TOKEN` | 仅含所需 scope 的 Agent Bearer token |

`ai-ops-mcp` 在 stdin/stdout 上运行 MCP 协议，通常应由 MCP client 拉起，不需要单独驻留：

```bash
AI_OPS_URL=http://127.0.0.1:8000 \
AI_OPS_TOKEN='<agent bearer token>' \
ai-ops-mcp
```

stdout 专用于协议帧，诊断只写 stderr。正常工具调用错误只返回稳定、脱敏的错误信封，不返回 Bearer
token、HTTP 原始正文、Publisher `raw_response` 或异常 traceback；启动级故障仍应按 stderr 日志处理。

## 接入 Codex

先用本机秘密管理器把 `AI_OPS_URL` 和 `AI_OPS_TOKEN` 注入**启动 Codex 的环境**，再在用户级
`~/.codex/config.toml` 中只声明需要继承的变量名：

```toml
[mcp_servers."ai-ops-auto"]
command = "ai-ops-mcp"
env_vars = ["AI_OPS_URL", "AI_OPS_TOKEN"]
enabled_tools = [
  "stage_content",
  "plan_publication",
  "request_approval",
  "schedule",
  "get_job_status",
  "collect_metrics",
  "review_performance",
]
default_tools_approval_mode = "writes"
```

`env_vars` 只转发变量名，不把 token 字面值写入 Codex 配置；`enabled_tools` 固定允许列表，
`default_tools_approval_mode = "writes"` 让带写语义的工具默认要求 Codex 本地调用确认。这只是额外一
层 client 确认，不替代 v1 独立 human principal 的业务审批；控制面仍会 fail closed。不要把真实
token 写入 Codex 配置、shell 脚本、截图或日志，也不要把 token 作为 MCP tool 参数交给模型。若本机
或组织策略更严格，以更严格的审批和秘密注入规则为准。

配置后应能看到且只看到上述 7 个 `ai-ops-auto` 工具。若 client 启动失败，先直接确认：

```bash
curl -fsS http://127.0.0.1:8000/health
ai-ops agent get-job-status 1
```

第二条命令还需要同一终端已设置 `AI_OPS_URL` 和 Agent `AI_OPS_TOKEN`；job 不存在时返回稳定的
领域错误也能证明鉴权和 HTTP 路径已经连通。

## 执行与证据边界

- MCP 写工具不会在 transport 层盲目重试。调用者应提供 8–128 字符的显式幂等键；同 principal、
  operation、key 和相同请求会复用账本结果，不同请求会冲突失败。
- `schedule` 只创建数据库中的 `PENDING` job，不直接发布。只有独立 `ai-ops worker` 正在运行且
  `AUTO_PUBLISH_ENABLED=true` 时，后台扫描才会执行到期发布；默认仍是 `false`。
- `collect_metrics` 是显式外部读取，并可能写入指标快照。`AUTO_PUBLISH_ENABLED=false` 不会把它
  变成离线操作。
- MCP 返回现有 v1 DTO 和稳定领域错误，不暴露凭证、宿主路径或适配器任意响应。平台返回结果未知时，
  仍要求人工 reconciliation。
- MCP initialize、tools/list 和 mock HTTP 测试只证明 Agent 接入契约，不证明任何真实平台发布、
  readback、指标采集或 Stable 成熟度。平台能力仍以
  [平台能力矩阵](platform-capabilities.md)和专用账号 canary 为准。

## 当前非目标

- 运营工具的远程托管、交互式 OAuth 授权和多租户账号系统。
- MCP Resources、Prompts、Agent memory 或自主执行循环。
- 通过 MCP 暴露 legacy 管理端点或 human 审批凭证。
- 把小红书等平台侧社区 MCP 直接 import 进控制面。
- 因 MCP 接入成功而提升任何 Publisher 的平台成熟度。

## 通过自己的 Agent 写稿和改稿

目标用户是已经在自己的 Agent 里积累了材料和写作习惯，同时用本工作台管理多个项目、作者文风和稿件的创作者。首版让用户在对话中把素材写成本项目的草稿，也可以按项目文风给现有稿件提修改。用户随时可以在工作台打开同一篇稿件继续编辑。

已有的暂存链路通过了本机实测。独立 Agent 凭证经 stdio 和 HTTP 两次提交相同的 1,980 字符正文与幂等键，测试库只出现一篇草稿，正文逐字符一致。这个结果覆盖已写好正文的保存与重试。[暂存服务](../src/ai_ops/agent_contract/service.py)

### 首版的两条用户路径

| 用户的指令 | Agent 与工作台的分工 | 用户看到的结果 |
| --- | --- | --- |
| “按周末家常菜的文风，把这些笔记写成公众号初稿。” | Agent 定位获授权项目，读取受众、写作规则和选定文风，用用户当前的模型撰写全文，调用已有的 `stage_content` 存稿。 | 返回稿件 ID 和工作台编辑链接，母稿进入所选项目。 |
| “把昨天那篇番茄豆腐煲的开头写短些，保留食材用量。” | Agent 在项目内按标题和日期查稿，读取原文及版本，提交针对该版本的段落修改。工作台校验并保存建议及差异。 | 在 Agent 和网页上都能核对改了哪些段落，作者可采纳、继续手改或保留原稿。 |

### 创作工具

在项目设置选「连接我的 Agent」，填写连接名称，勾选读稿、建稿、提修改建议。复制配置到能启动本机 stdio 进程的客户端，测试连接应显示所选项目。每个连接绑定一个项目；一次性令牌只在创建成功时显示。更换电脑可新建连接，停用旧连接后下一次请求即失效。管理连接需已配置工作台管理密钥。

配置指定 `AI_OPS_MCP_PROFILE=creator`、`AI_OPS_URL` 和 `AI_OPS_TOKEN`，命令使用本机虚拟环境中的 `ai-ops-mcp`。选择「本机 Codex（个人配置，含令牌）」可直接使用个人目录下的 `.codex/config.toml`，无需设置 Windows 环境变量。重新连接 MCP 后可调用 `list_projects` 验证项目归属。

| 工具 | 输入与输出 |
| --- | --- |
| `list_projects`、`get_writing_context` | 列出该连接可用的项目。按项目返回受众、写作规则和可选文风版本，允许用户消除同名项目或多版本的歧义。 |
| `import_local_markdown` | 本机 stdio 工具。传入项目和作者指定的 Markdown 绝对路径；工具从稿件目录读取引用的 PNG/JPEG，将原图存入项目，再按原位置保存正文。返回稿件 ID、版本摘要和编辑链接。 |
| `import_article_file` | 导入对话附件或客户端可读的文件。传入项目、原文件名、完整正文和可选标题。含本地配图时附上相对路径与同一项目连接上传所得的附件 ID。同一连接重试同一输入会返回原稿件。 |
| `list_publication_accounts`、`publish_wechat_article`、`get_publication_status` | 需单独授予「允许直接公开发表到本项目的公众号」。依次选择可发表的账号、用稿件 ID 和版本摘要发表、按任务 ID 查询回执。对于微信已受理且仍在处理的发表任务，查询会访问微信并保存最新确认结果。返回公开链接时可打开文章。 |
| `list_drafts`、`get_draft` | 按项目、标题或日期查草稿，列表分页。选中后才读取所需稿件的全文、基准版本和编辑链接。 |
| `stage_content` | 传 `topic_id`、标题、完整正文、`content_type`（`long_article` 或 `image_text`）及幂等键。返回稿件 ID、摘要哈希和可打开的 `edit_url`。 |
| `propose_revision` | 传项目、稿件 ID、`base_version`、`changes`（段落编号与替换正文）、可选文风及幂等键。返回差异和编辑链接。若网页保存了新版，返回 `revision_conflict`，应重读后用新的幂等键提议。 |
| `generate_draft`（可选） | 传项目、`material` 原始素材、`instructions` 写作要求、可选文风和幂等键，调用工作台选定的模型，保存完整草稿并返回编辑链接。需要「新建草稿」和「允许按需调用工作台模型」。 |
| `optimize_draft`（可选） | 传项目、稿件 ID、`base_version`、`instructions`、可选文风和幂等键，调用工作台模型对编号段落提议。需要「读稿」「提修改建议」和模型授权。 |

常规写作使用 Agent 自带的模型。希望使用工作台额度时，明确告诉 Agent「请用工作台模型，根据这份素材生成草稿」或「请用工作台模型给这篇稿件提修改建议」。工作台按其现有 `LLM_DEFAULT` 和账号配置执行，使用项目受众、写作要求和选定文风。两类建议都经过段落编号、数字、引文及链接校验。作者在网页核对差异并定稿。[段落建议与版本检查](../src/ai_ops/content/manuscript.py)

相同请求重试时沿用同一幂等键。成功后返回原结果，并发请求返回 `operation_in_progress`。模型等待时可以撤销连接或手工编辑原文，保存结果前会再次检查授权和稿件版本。模型报错或超时可使用原键重试，模型服务可能按每次推理尝试计费。

本机已使用真实 Streamable HTTP 客户端和已登录的 Codex 在临时库联调。自编的社区阅读角素材生成《在纸桥社区阅读角写下想读的书名》，正文 83 字符、两段。第二次调用工作台模型返回七行改稿差异，回读初稿正文一致。两项成功请求分别用原键重放，库中最终有一篇稿件、两条创作记录、零个发布任务。项目试点统计读取各自数据库，不包含这个临时样例。

### 云端 Agent 接入

1. 工作台管理员在服务环境设置 `CREATOR_MCP_PUBLIC_ORIGIN=https://write.example.com`，替换为自己实际控制的 HTTPS 来源并重启 API。已有客户端能访问的 HTTPS 入口须把 `/mcp/creator` 转发到工作台，保留 Host，向应用正确传达 HTTPS scheme。如需导入本地配图，另配置下文的图片上传路由。连接设置仅注册端点，公网域名、证书及网络路由由部署方配置。本机联调可使用 `http://127.0.0.1:8000`。
2. 在所选项目的「连接我的 Agent」勾选「允许云端 Agent 远程连接」及所需创作权限。每个连接绑定一个项目，凭证只在创建时显示一次，既有本地连接需新建授权才能使用远程入口。
3. 在支持自定义 Bearer 的客户端选择 Streamable HTTP，粘贴页面给出的完整 URL 与令牌，认证头使用 `Authorization: Bearer <项目专用令牌>`。页面亦提供将令牌放在 `AI_OPS_TOKEN` 环境变量中的 Codex TOML 配置。仅提供 OAuth 登录的客户端需要 OAuth 授权流程，当前连接方式适用于允许手动添加 Bearer 的客户端。[MCP 传输规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) [MCP 授权规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
4. 在远程工作台同源页面点击「测试连接」，或让 Agent 调用 `list_projects` 核对项目。服务在每个远程请求验证凭证及来源。撤销后，已打开的客户端下一次请求也会收到拒绝。管理员清空 `CREATOR_MCP_PUBLIC_ORIGIN` 并重启可关闭整个远程入口。

### 把文章文件交给 Codex

1. 把文章拖进对话，或告诉 Codex 要读取的本地文件。Markdown、纯文本可直接传全文。Word 等文档由 Agent 提取正文后传入，保留段落与文章末尾。工作台按指定标题、Markdown 属性中的标题、首行一级标题、文件名的顺序取题。
2. 说「把这个文件按原文存进公众号项目的内容库」。Agent 返回编辑链接。在网页修改后，Agent 可用 `get_draft` 取得最新内容摘要。
3. 希望立即发表时，可以一次说「用工作台 MCP，把这个 Markdown 连同配图存入本项目，并发表到『周末厨房』公众号，不群发」。打开返回链接，在「稿件详情」核对图文。带图导入默认使用第一张引用图片作封面，纯文字稿可自动配标题封面。工作台保留原图，发表时把正文配图上传微信，将微信返回的地址写入本次投递的 HTML，并单独上传封面。换图后须重新核对版本。
4. 新建连接时勾选直接发表，展开「配置公众号发表接口」为所选账号保存 AppID 和 AppSecret，并使用该连接的客户端配置。对应账号需要开通微信发表接口，工作台部署需启用 `WECHAT_MP_API_PUBLISHER_ENABLED=true`。只有扫码会话的账号可先入库。微信已受理时可说「查一下刚才的发表结果」。回执不明时查原记录，同一发表指令复用同一任务。

### 远程客户端提交 Markdown 配图

客户端从作者提供的文件或附件中读取图片。向同一工作台发送 `POST /v1/creation/projects/{topic_id}/images`，使用创作连接的 Bearer 令牌、`Content-Type: application/octet-stream`，请求体为一张 PNG 或 JPEG 的原始字节。返回的 `attachment_id` 可复用，同一连接重复上传相同字节得到同一个 ID。通过反向代理提供远程带图导入时，除 `/mcp/creator` 外，代理还需转发此上传路由。

随后调用 `import_article_file`，例如正文含 `![对比图](images/compare.png)` 时，在同一请求中提供 `images: [{"path":"images/compare.png","attachment_id":42}]`，其中 42 替换为上传结果。工作台会检查每处本地配图引用。缺图时按提示补齐，再重试导入。图片在项目内可预览；只入库不产生微信发表任务。

### 项目试点数据

「项目 Agent 使用情况」读取当前项目连接的实际创作账本和网页定稿记录，按连接计数。一个作者可拥有多个连接。

- 「已接通」按成功读取授权项目或首次成功存稿、提议计数。「已存稿连接」是其中成功存过一篇以上草稿的连接数。重复调用同一成功幂等请求只计一次。
- 「完整采纳」要求定稿正文与这条创作建议逐字相同，且确实修改了原文。手工混合改写不会计入。引入采纳追踪前的建议可以计入建议总数，可验证的采纳从启用追踪时开始。工作台模型次数只计成功保存的创作结果。
- 「首周复用」取首次接通已满七天的连接，检查其在接通后七天内有没有相隔至少 24 小时的两次成功存稿或提议。首次连接和成功写作时间取现有记录中可验证的最早时间。页面会在无记录或观察期未满时显示相应状态。
