# 飞书岗位桥接上线前核对

飞书岗位桥接上线前需分别核对本机用户总线、Orca 发件会话和飞书 SDK 启动凭据。

## Orca 发件会话

- 用 `orca auth status --json` 查看宿主登录，用 `orca status --json` 查看运行时和当前调用者。在干净的服务环境中，即使宿主已登录且运行时可达，`result.caller` 也可能为空。此时对原生 Chat 指定 `orca orchestration check --peek --terminal orca_session_id:<会话编号>` 会被 Orca 拒绝。`orca agent show` 和 `orca bot chats` 可用于定位会话。 [Orca CLI Orchestration](https://orca.dev/docs/cli/orchestration)
- 本人可选择已有的独立 Orca 会话，或通过 Orca 正常新建一个专用会话。恢复后从该会话内部执行 `orca status --json` 和 `orca orchestration check --peek --json`，核对 `result.caller.orcaSessionId` 一致、`live` 为 `true`，且只读查信成功。Orca 支持部分配置下的会话恢复，也支持将 Bot 定时任务指向指定会话。两者都在 Orca 内部运行，当前版本没有查到可让独立 systemd 服务使用的持久发件授权。WSL 完整重启后的身份恢复仍需实机复核。 [Orca Bot 会话](https://orca.dev/docs/bots) · [Orca 定时任务](https://orca.dev/docs/cli/automations) · [Orca 外部调用者的回信限制](https://github.com/stablyai/orca/issues/45310)
- 上线选择是先启用自动收件及飞书回执、由授权 Orca 会话触发队列转发，或等 Orca 提供受支持的后台双向发件入口再启用。宿主若需要初始化登录，官方 CLI 的 `orca auth login` 通过浏览器审批完成。

## 飞书应用凭据

- 启动用户应为每个岗位运行 `lark-cli --profile <名称> whoami --as bot`，检查 App ID 匹配、身份为 `bot`、状态为 `ready`。官方 `profile add --app-secret-stdin` 可由本机授权来源供给标准输入，初始化 Bot profile 不需要 OAuth 用户授权。 [lark-cli 配置实现](https://github.com/larksuite/cli/blob/main/internal/core/config.go)
- 当前 SDK 监听仍接收原始事件头并检查应用和租户。已装 lark-cli 的 `event schema im.message.receive_v1 --json` 显示该命令的标准化输出缺少 `app_id` 和 `tenant_key`。同一应用在切换时只保留一个长连接，包括 SDK 和 lark-cli 事件消费端。 [lark-cli 消息事件说明](https://github.com/larksuite/cli/blob/main/skills/lark-event/references/lark-event-im.md)
- SDK 的启动凭据由已授权的本机来源给 systemd `LoadCredential`。默认按岗连接本机 Unix 凭据套接字，或由已授权的提供方维护专用凭据文件并配置实例 drop-in。进程通过 `$CREDENTIALS_DIRECTORY/feishu-app-secret` 读取。lark-cli profile 供 CLI 调用，SDK 的凭据入口需单独验收。安装前仅核对可用性和绑定，每次启动只向对应实例提供它的应用密钥。 [systemd 249 服务凭据](https://github.com/systemd/systemd/blob/v249/man/systemd.exec.xml)

## 维护窗口验收

1. 核对 WSL 用户 D-Bus 会话和用户管理器可用。用 `systemctl --user show -p Version` 及现有服务状态核对控制通路。若工作台正在同一窗口切换，先验收 Windows 侧可达性、飞书引用库回读和独立素材接收器健康。
2. 核对本机授权凭据提供方在预期启动阶段可用。三个岗位分别核对飞书应用、本人私聊、目标 Bot 会话和独立的 Orca 发件会话。启动一岗之前确认同一应用的临时监听已退出，保留已有 SQLite 状态。
3. 维护窗口内按批准的验收范围从一岗开始。确认服务可以恢复待收发记录，Orca 只投指定岗位会话，岗位回复回到原飞书私聊，同一来信重投只入队一次，回执重试沿用同一请求 UUID。WSL 和 Orca 重启后分别复核，再放行其余两岗。
