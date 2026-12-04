# 部署指南（Alpha）

`ai-ops-auto` 尚处于 Alpha。本文档给出当前有证据支持的自托管拓扑，不构成高可用或无人值守承诺。

## 支持的拓扑

API 和调度 worker 必须分进程：

```text
TLS reverse proxy
       |
       v
  one API process -------- database
                              ^
                              |
                       one worker process
                              |
                    browser/external tools
```

```bash
ai-ops serve
ai-ops worker
```

API lifespan 不启动 APScheduler。`ai-ops worker` 是唯一调度 owner，负责到期发布/指标任务、健康检查
和报表 cron。`AUTO_PUBLISH_ENABLED=false` 时 worker 仍应运行：它不执行自动发布，但已成功发布
内容的持久指标读取、健康检查和报表任务仍会运行。

“唯一 worker”目前由部署者保证，项目尚无 leader lease。不要同时启动两个 worker；原子 job
claim 不能阻止健康检查、报表等 cron 被重复注册。

目前建议单 API + 单 worker。在完成多副本压力和故障恢复验证前，不要使用 Gunicorn 多 worker、
Kubernetes 多副本或把本项目描述为分布式系统。当前调度后端只有 APScheduler，不支持 Celery。

## 环境需求

- Python 3.11 或 3.12。
- Linux/macOS；建议先在目标 OS 上对适配器做 canary。
- SQLite 只用于单机低并发验证；长期自托管优先 PostgreSQL 14+。
- 只有真实浏览器发布时才需要 Chrome/Playwright/Camoufox 等平台工具。
- 视频产物可以很大；`data/` 需要持久化和容量监控。

## 关键配置

从 `.env.example` 开始，不要复用其他环境的 `.env`。

| 变量 | 要求 |
|---|---|
| `DATABASE_URL` | API 与 worker 必须指向同一数据库 |
| `FERNET_KEY` | 必须持久保存；只加密数据库 credential blob，丢失后无法解密；不覆盖磁盘 profile/OAuth/cookie |
| `API_KEY` | 非空强随机值；legacy 管理端点的全权限 key，不能提供给 Agent |
| `AGENT_PRINCIPALS` | `/v1` 独立 Bearer principal 的 JSON 数组；只保存 token SHA-256；Agent 与 human approver 必须分离 |
| `AGENT_ASSET_IMPORT_ROOT` | v1 素材受控收件目录；只允许普通文件，不能与 vault 重叠 |
| `AGENT_ASSET_VAULT_ROOT` | API 写、worker 读的持久 SHA-256 内容仓库；两进程必须挂载同一目录 |
| `AGENT_ASSET_MAX_BYTES` | 单个素材流式入库上限；默认 512 MiB，按平台与容量策略下调 |
| `AGENT_ASSET_MAX_TOTAL_BYTES` | 单份 v1 内容快照的素材总量上限；默认 2 GiB，不得小于单文件上限 |
| `AGENT_METRICS_COLLECTION_TIMEOUT_SECONDS` | v1 手动指标回采超时；默认 120 秒 |
| `AGENT_EXTERNAL_OPERATION_LEASE_SECONDS` | 外部读取幂等 lease；默认 300 秒，必须大于手动指标回采超时加 30 秒事务收尾余量 |
| `PUBLISHER_PLUGIN_ALLOWLIST` | 默认 `[]`；JSON selector 数组。非空表示授权固定发行包的同进程 Python 代码执行 |
| `AUTO_PUBLISH_ENABLED` | 默认 `false`；只控制后台扫描，真账号 canary 完成后才显式打开 |
| `SCHEDULER_BACKEND` | 只能是 `apscheduler` |
| `SCHEDULER_TIMEZONE` | 健康检查/报表 cron 的业务时区，默认 `Asia/Shanghai` |
| `SCHEDULER_POLL_SECONDS` | 持久任务扫描周期，默认 15 秒 |
| `SCHEDULER_MAX_CONCURRENCY` | 同时执行的发布上限，默认 4；按机器/浏览器容量下调 |
| `METRICS_TASK_COLLECTION_TIMEOUT_SECONDS` | 单次自动指标读取超时，默认 120 秒 |
| `METRICS_TASK_LEASE_SECONDS` | 自动指标任务 owner lease，默认 300 秒，必须大于自动指标读取超时加 30 秒事务收尾余量 |
| `METRICS_TASK_ACCOUNT_LOCK_TIMEOUT_SECONDS` | 自动指标任务等待账号锁的短超时，默认 1 秒；忙账号会无损延后，避免占满批次 |
| `METRICS_TASK_MAX_ATTEMPTS` | 每个固定窗口最多调用 collector 的次数，默认 5，范围 1–20 |
| `METRICS_TASK_RETRY_BASE_SECONDS` | 自动指标读取指数退避基数，默认 300 秒；重试不会越过窗口截止时间 |
| `METRICS_TASK_MAX_CONCURRENCY` | 同时执行的自动指标读取上限，默认 4；与发布并发独立 |
| `JOB_RETRY_BASE_SECONDS` | 重试基础退避，默认 60 秒 |
| `JOB_EXECUTION_TIMEOUT_SECONDS` | 单次 Publisher hard timeout，默认 1800 秒 |
| `JOB_RUNNING_TIMEOUT_SECONDS` | 失联 `RUNNING` 的 fail-closed 阈值，默认 7200 秒，必须大于执行超时 |
| `LOG_FORMAT` | 本地可用 `text`，日志平台建议 `json` |

生成密钥：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python -c "import secrets; print(secrets.token_urlsafe(32))"
ai-ops gen-principal-token  # 每个 v1 principal 单独生成；raw token 只交给该调用方
```

第一个输出用于 `FERNET_KEY`，第二个用于 `API_KEY`。手工放入部署密钥管理系统，不要把值写进
Dockerfile、Compose YAML、Shell 历史或 Git。

Agent 调用应只使用 [Agent contract v1](agent-contract.md) 的 Bearer principal，不得持有 legacy
`API_KEY`。后者可以调用显式副作用管理端点；生产中必须非空、独立生成，并只经 TLS 和操作员访问
边界使用。`approval:read` / `approval:decide` 只能授予独立的 human principal，且应用会拒绝请求者/
计划创建者自签；审批客户端必须先读取脱敏快照，再把实际审阅的 `plan_digest` 作为
`expected_plan_digest` 回传。部署者仍必须把 human token 放在 Agent 无法读取的 SSO、审批系统或
硬件密钥边界。注意 `approval:read` 不只是元数据权限：它也能下载该审批绑定的原始素材字节，必须
按敏感内容读取权限分发、轮换和审计。

`AGENT_ASSET_IMPORT_ROOT` 是受控收件箱，不是任意宿主路径上传能力；让上游用独立系统账号写入，
不要授予其 vault 写权限。两个根目录必须分离且不能互相包含。API 会拒绝越界、symlink、设备和
超限文件，把字节原子复制到内容寻址 vault；计划保存不可变快照，并校验单文件与快照总量上限。
安全规范化的存储后缀作为独立元数据进入 `content_digest`；排程和 worker 会重算路径、大小与 SHA-256。
`AGENT_ASSET_VAULT_ROOT` 必须与数据库一样持久化，并由 API/worker 共享；备份和恢复时
保持两者一致。知乎/YouTube/SAU 和浏览器的磁盘 profile 还需用专用系统用户、`0700/0600` 权限和
受控备份单独保护。当前 v1 素材导入要求 POSIX `dir_fd`、`O_NOFOLLOW` 和安全 link/unlink 原语；
缺少这些能力的平台会 fail closed，不能降级成路径字符串检查。Windows 可运行其他控制面功能，
但在提供等价安全实现前不能承载带素材的 v1 exact 工作流。

第三方 Publisher 插件必须先在部署器中锁定版本/hash 并完成人工代码与依赖审阅；项目不会在线
安装插件，也不会替 operator 修改 `.env`。启用前依次运行：

```bash
ai-ops plugins list --json
ai-ops plugins doctor --json
ai-ops doctor
```

第一条只读 metadata；第二条会 import allowlist 中的受信任代码并校验 manifest/factory，但不会调用
login/publish/health/metrics。顶层 doctor 仍不加载第三方代码，且会用 WARN 提示已启用插件，因此
这条部署检查不使用 `--strict`。任何 enabled selector 缺失、重名或
契约不兼容都会让 Publisher routing fail closed；API/doctor 仍可启动以便修复。插件与控制面同进程，
不是权限沙箱，具体供应链与开发约束见 [Publisher Plugin SDK v1](publisher-plugins.md)。

core 内建的 v1 exact 计划当前只接受显式启用、且已绑定 `whoami.id` 稳定公开身份的知乎 CLI
（`0.2.4`）渲染器。通过 SDK 完整校验的受信任插件也可声明 namespaced exact renderer；这只扩展
适配器来源，不改变人工审批、账号身份和平台 evidence 门槛。计划/审批包绑定 Publisher kind、renderer identity、contract/adapter version、目标平台
账号身份、无宿主路径的 payload projection 与摘要；worker 只能调用该 Publisher，执行写入前会
再次读取并比对账号身份与 payload，不允许 fallback。知乎投影依赖精确锁定的
`markdown==3.10.3`。YouTube CLI（`v1.25.5`）因缺少可审计的只读频道身份探针，仅保留 legacy
canary，不进入 v1 exact。其他平台、未启用的 CLI、不支持的内容形状或版本/身份/payload 漂移均
fail closed；部署时不要把浏览器/SAU fallback 当成 v1 保底路径。这是执行一致性契约，不是 Stable
平台证据。

人工审批工作站先运行 `get-approval`，再按审阅包里的 `asset_id` 使用
`download-approval-asset --output <new-file>` 取回精确字节。客户端拒绝覆盖已有文件，并校验响应的
长度和 SHA-256 后原子落盘。POSIX 上输出目录必须已存在、归当前用户所有，且不得对 group/world
可写；输出文件必须是新路径。服务端在已验证 SHA-256 的同一文件句柄上直接流式返回，不重新打开
vault 路径，并且拒绝 `Range` 请求（HTTP 416）。反向代理必须允许该只读响应流式传输、不自行开启分段/
缓存转码，遵守应用返回的 `no-store`，且
不得记录 Bearer token、下载内容或宿主 vault 路径；下载上限和超时应与部署容量策略一致。

## 源码部署

```bash
git clone https://github.com/PeterGuy326/ai-ops-auto.git /opt/ai-ops-auto
cd /opt/ai-ops-auto

python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[postgres]"  # SQLite 可用 pip install -e .
```

把密钥管理系统注入的环境变量提供给两个进程，然后在**单一管理步骤**中安全初始化/迁移：

```bash
ai-ops init-db
alembic current
```

该命令内部使用 Alembic；未知的无版本业务库会直接拒绝，不会猜测版本或覆盖 schema。

分别用 systemd/supervisor 等进程管理器启动：

```bash
ai-ops serve --host 127.0.0.1 --port 8000
ai-ops worker
```

反向代理负责 TLS、请求大小上限、超时和与公网的隔离。不建议直接向公网绑定 `0.0.0.0:8000`。

## Linux / WSL 本地工作台

在专用部署目录检出固定版本。Alembic 配置将 `%` 用于插值，部署目录路径需避开该字符。
服务和迁移都从该目录读取应用的 `.env`，并使用其中的相对路径。
准备受限权限的 `.env`，配置持久的数据库与数据目录、`API_KEY` 和 `FERNET_KEY`。
需要保留现有凭证时须沿用原密钥，并逐项核对浏览器 profile、素材库、vault 和本地 Agent 路径。
systemd 用户管理器的同名环境变量会覆盖 `.env`，因此应清除意外的全局覆盖项。

```bash
uv sync --locked --python 3.11
npm --prefix frontend ci
npm --prefix frontend run build
systemctl --user show --property=Version
./scripts/install_workbench_service.sh install
./scripts/install_workbench_service.sh migrate
systemctl --user enable --now aiops-serve.service
curl -fsS http://127.0.0.1:8000/health
curl -fsS -o /dev/null http://127.0.0.1:8000/admin/
```

使用 PostgreSQL 时在 `uv sync` 中加 `--extra postgres`。安装只写入用户 unit 并重新加载配置。
迁移通过同一用户管理器执行一次 `ai-ops init-db`，适用于空库或可识别的旧 revision。
服务绑定 `127.0.0.1`，保留 `--desktop-login`，异常退出后自动重启。它要求数据库已到当前
head，正常启动和重启都不会自动升级数据库。保持迁移单一执行者，升级共享数据库前先暂停写入方。

在支持 systemd 的 WSL 发行版或 Linux 主机上，由操作员执行
`loginctl show-user "$USER" -p Linger` 确认值为 `yes`。需要用户管理器在无登录会话时启动，可授权执行
`loginctl enable-linger "$USER"`。WSL 下由 Windows 启动发行版后，用户 unit 随该发行版启动。

```bash
systemctl --user status aiops-serve.service
systemctl --user restart aiops-serve.service
journalctl --user -u aiops-serve.service -n 100 --no-pager
journalctl --user -u aiops-serve-migrate.service -n 100 --no-pager
./scripts/open_news_desk.sh
```

### 隔离验收与现场切换

1. 在独立 checkout 中使用专用 SQLite、数据目录和测试密钥，安装
   `./scripts/install_workbench_service.sh install aiops-serve-canary.service 18025`，
   执行 `./scripts/install_workbench_service.sh migrate aiops-serve-canary.service`，再用
   `systemctl --user enable --now aiops-serve-canary.service` 启动。核对端口 18025 的
   `/health`、`/admin/`、重启后的服务状态和 `systemctl --user is-enabled aiops-serve-canary.service`。
   验收完成后执行 `systemctl --user disable --now aiops-serve-canary.service`。
2. 确认现场 systemd 用户总线可用、候选版本包含部署所需的路由与功能，并记录旧 checkout、
   启动参数和 revision。若现场临时服务需要本地分支的飞书引用工作台路由，先确认候选版本
   提供同等入口。单独核对 `aiops-feishu-inbox.service` 正在运行及其存储位置，让接收服务继续
   使用原部署目录和引用数据。若发现它也写入待迁移的业务库，现场切换需要先解决该共享写入。
3. 在备份副本上从现场 revision 验证升级。切换窗口内暂停共享业务库的 worker 和旧工作台，
   停止 `aiops-article-preview.service` 后确认端口 8000 空闲，取得最终一致备份。
   SQLite 用备份 API 或停写后的数据库备份流程，保留相配套的数据、vault、profile 和密钥。
   安装并迁移稳定部署目录，启动 `aiops-serve.service`，检查原端口、工作台登录、已有数据和
   Bot 链接，并确认飞书接收服务继续在线。通过验收后再恢复原有 worker。
4. 若切换失败，停止并禁用新 unit，暂停业务库写入并保全切换期间的新增数据。若 DB 已升级
   且旧代码需要旧 schema，恢复与旧版本对应的切换前备份。确认端口释放后，从记录的旧目录、
   旧环境和参数恢复临时工作台，验证 `/health`、`/admin/` 及飞书接收进程，再恢复业务库写入。

## Docker

根目录 Dockerfile 包含 Python API/worker、Alembic 迁移与服务端 HTML 模板，但**不包含**：

- React `frontend/dist`。
- Playwright/Camoufox 浏览器二进制。
- social-auto-upload、MoneyPrinterTurbo、FunClip 等外部仓库。
- 真实平台凭证。

因此基础镜像可以运行控制面和本地 SQLite 演示数据路径；当前还没有完整 Fake Publisher 闭环。
真平台 Publisher 需要额外、经过验证的运行镜像。

```bash
docker build -t ai-ops-auto:local .
```

Compose 最小拓扑示例：

```yaml
services:
  api:
    image: ai-ops-auto:local
    env_file: [.env]
    ports: ["127.0.0.1:8000:8000"]
    volumes: ["ai_ops_data:/app/data"]
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8000/health"]
      interval: 30s
      timeout: 5s
      retries: 5

  worker:
    image: ai-ops-auto:local
    command: ["ai-ops", "worker"]
    env_file: [.env]
    environment:
      SKIP_MIGRATIONS: "1"
    volumes: ["ai_ops_data:/app/data"]
    depends_on:
      api:
        condition: service_healthy

volumes:
  ai_ops_data:
```

API 容器的 entrypoint 执行 `ai-ops init-db` 安全迁移；worker 在 API 就绪后启动并显式跳过重复迁移。
在 Kubernetes 中应当改为单独 migration Job/initContainer，两个业务容器均设置 `SKIP_MIGRATIONS=1`。
当前不建议部署多副本。

## 启动验收

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS -H "X-API-Key: <redacted>" http://127.0.0.1:8000/topics
```

另外检查：

- API 和 worker 都只记录脱敏的数据库信息，不出现完整 `DATABASE_URL`。
- worker 日志明确输出 `AUTO_PUBLISH_ENABLED` 状态。
- `false` 时已到期 PublishJob 没有被自动执行。
- `false` 时已成功发布内容的到期 MetricsCollectionTask 仍会执行外部只读采集；如需完全停止
  平台访问，应停止 worker，而不只是关闭自动发布。
- `false` 时 `/jobs/{id}/run` 等显式管理端点仍可产生副作用；验收时同时检查管理端访问边界。
- 通知目标和外部端点只来自当前部署配置，不是代码默认值。
- 开启自动发布前检查待执行 backlog；关闭期间积压的到期任务在开关打开后可能很快被扫描到。

## 打开真实发布

先完成下列门禁：

1. 平台在 [能力矩阵](platform-capabilities.md) 中不是 Stub。
2. 使用专用测试账号，记录适配器与上游精确版本。
3. 人工审核内容、目标账号、时间和平台条款。
4. 单账号、单平台、最小配额跑 canary，确认 post id/url 或等价服务端证据。
5. 备份数据库，配置告警，再设置 `AUTO_PUBLISH_ENABLED=true` 并重启 worker。

不要用“发布失败后立即再发一条覆盖”作为安全策略。这可能创建第二条公开内容；
应先停止 worker、确认平台端真实状态，再由人决定后续。

## 升级

1. 记录当前 commit/镜像 digest，备份数据库、Agent asset vault 和 `FERNET_KEY`。
2. 停止 worker，避免升级期间开始新的外部副作用。
3. 审查待应用 Alembic migration，在备份/预发数据上验证。
4. 安装新代码或拉取已验证镜像，执行一次 `ai-ops init-db`。
5. 启动 API 并验证读写，再启动 worker。
6. 保持自动发布关闭，直到新版本 canary 完成。

首次升级到持久指标账本后，worker 会有界补齐带 `platform_post_id` 的历史成功 job。仍在固定
宽限期内的窗口可以执行；已经过期的窗口直接记录为失败，不会用升级时的当前数据冒充旧的
1h/24h/7d 快照。启动前应先评估该只读 backlog，并确认 collector 凭证仍有效。

## 回滚

不要在没有审查 migration 的情况下盲目执行 `alembic downgrade -1`；downgrade 可能丢字段/数据。
首选恢复经过验证的数据库备份与对应代码/镜像。回滚前先停 worker，回滚后保持
`AUTO_PUBLISH_ENABLED=false` 并重新 canary。

## 已知限制

- 没有已验证的高可用/多区域部署。
- 没有 worker leader lease；单 worker 是部署约束，不是代码层选主。
- 硬退出时已 claim 的 `RUNNING` 任务会在失联阈值后 fail-closed 到失败状态，不会自动重发。
  先核对平台端是否已经成功，再人工处置，避免重复发布。
- 指标任务本身可重启恢复，但没有 post identity、真实 collector 或有效凭证时只会得到明确失败，
  不能视为平台数据已经闭环。
- 指标 lease 防止旧 owner 提交和重复持久化快照，但不保证平台读取 exactly once；collector 返回后、
  数据库事务提交前的进程崩溃可能使恢复任务再次读取平台数据。
- worker 有统一执行超时，但部分 subprocess adapter 尚未保证取消时终止其子进程；生产环境仍需
  进程级监控和告警保护。
- 大多数平台 Publisher 不是 Stable，平台 UI 改版会使 selector 失效。
- 基础 Docker 镜像不能单独完成真实浏览器发布。
- 不是所有 Publisher 都返回 post identity 或真实 metrics，数据回流不应视为全平台闭环。
- 发布是不可逆外部副作用，运营者对账号、内容和平台合规负责。
