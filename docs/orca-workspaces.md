# Orca 独立开发环境

在 Linux 或 WSL 中打开这个仓库。选择 **AI Ops · Docker (SSH)** 后，Orca 为每个工作区启动一个本地容器，通过仅绑定到 `127.0.0.1` 的随机 SSH 端口连接。容器从 GitHub 克隆公开仓库，Orca 再从选定的基线创建关联工作树。主机上尚未提交的修改、`.env`、数据库和浏览器会话不会带入容器。

## 准备主机

- 在运行 Orca 的同一 Linux 或 WSL 环境中安装 Bash、Python 3、Git、OpenSSH、GitHub CLI 和 Docker Engine，使用本地 Unix socket。Windows 上从 WSL 打开仓库。
- 使用已有的 SSH 密钥对。脚本依次查找 `~/.ssh/id_ed25519`、`~/.ssh/id_rsa` 和相应的 `.pub` 文件。可通过 `ORCA_SSH_IDENTITY_FILE` 指定其他密钥的绝对路径。加密密钥需要提前在 SSH agent 中解锁。容器只接收公钥。
- 在主机上用 `gh auth status --hostname github.com` 确认当前账号有仓库写权限。只有带 Git 写权限检查的诊断需要这个账号。

在仓库根目录执行 `build`，首次构建需要联网下载依赖。要使用 Codex，再执行 `login`，由本人在浏览器中完成设备授权。

```bash
./scripts/orca-vm/docker.sh build
./scripts/orca-vm/docker.sh login
./scripts/orca-vm/docker.sh status
```

构建只发送 `scripts/orca-vm/` 中列入白名单的文件。镜像 ID 保存在 Git 共用目录的 `orca-vm/docker.json`，同一仓库的其他 worktree 可以复用。镜像提供 Node.js 22、Python 3.11、uv、Git、GitHub CLI、Codex、FFmpeg 和中日韩字体。工具链变更后重新执行 `build`，已有容器继续使用原镜像。

Codex 在专用的本地 Docker 卷 `ai-ops-auto-orca-codex` 中完成登录。工作区只读挂载该卷，各自的会话、配置和缓存保留在自己的容器中。**只在可信分支上使用该环境**，容器中的程序可以读取登录凭据。

未登录时工作区仍能启动，环境检查会保留 `agent.codex` 警告。此时可以开发、构建和测试，Codex 需要完成登录后才能使用。`login` 和 `status` 都会严格检查授权状态，未登录时返回非零退出码。

登录后用 `status` 在新容器中确认 `"signedIn":true`。如果仍未登录，检查登录终端和 Orca 是否使用同一 WSL 发行版、Docker context 和卷名。如果通过 `ORCA_CODEX_VOLUME` 指定了其他卷，两端需要使用相同的值。授权过期时重新执行 `login`。不要导出或上传凭据卷，也不要把主机的 `~/.codex` 挂进容器。

## 检查并使用

在 Orca 启动的 WSL 终端中运行以下检查。若在普通 Linux 终端运行，请使用 Orca IDE 的 `orca-ide` 命令。

```bash
orca vm recipe doctor ai-ops --json
```

静态检查可在功能分支运行。确认需要实际创建并销毁测试容器后，再执行 `orca vm recipe doctor ai-ops --provision --json`。**Run on** 从主检出目录读取 `orca.yaml`。合并后先更新主检出目录，再从菜单选择该环境。

工作区的 `scripts.setup` 按 `uv.lock` 安装开发、飞书和简历解析依赖，在 `frontend/` 运行 `npm ci` 和生产构建，并将当前 worktree 的 `data/ai_ops.db` 初始化到最新迁移版本。重复执行不会重置数据库。它不会创建 `.env`、生成密钥、启动 worker 或调用发布平台。

离线开发不需要生产凭据。启动 API 时可能提示缺少 `FERNET_KEY`、`API_KEY` 和 `FEISHU_WEBHOOK_URL`，分别影响账号凭据加密、受保护的管理接口和飞书告警。需要这些功能时通过运行时环境注入相应配置，保持 `AUTO_PUBLISH_ENABLED=false`。

在工作区的终端验证离线链路，记下 `pwd` 输出的容器内路径。

```bash
pwd
source .venv/bin/activate
ai-ops doctor
ai-ops demo
python -m pytest -q
```

在主机上找到对应容器，然后传入上一步的路径。使用实际的工作区路径可确保检查当前分支。

```bash
docker ps --filter label=ai-ops-auto.orca.instance --format '{{.ID}} {{.Names}}'
./scripts/orca-vm/docker.sh doctor "容器ID" "容器内工作区路径"
```

该命令在容器内执行 `orca vm env doctor --run-setup --json`。通过 `docker exec --env` 短暂传入 `gh auth token` 的结果，供 Git 用 `GIT_ASKPASS` 完成推送权限预检。诊断结束即移除助手脚本。

普通 SSH 会话可以匿名拉取公开仓库，没有常驻 GitHub 写权限。直接在没有凭据的 SSH 会话运行诊断时，推送预检会失败。

## 暂停与清理

暂停会停止容器，恢复后重新读取端口并校验主机公钥。删除工作区会移除对应容器和匹配的 SSH 记录，**请先保存需要保留的提交与文件**。

镜像和登录卷会保留以供后续工作区使用。若要彻底清理，在确认已删除全部相关工作区并且不再需要登录状态后，可分别用 `docker volume rm ai-ops-auto-orca-codex` 和 `docker image rm ai-ops-auto-orca:base` 删除它们。
