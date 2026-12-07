# 本地媒体录制

Agent 可以调用 `ai-ops materials capture` 录制教学页面或保存 OBS 回放。命令使用本机 CPU/GPU 和磁盘，不需要模型、云端服务或发布账号。成功时 stdout 返回一条 JSON，含产物路径、宽高和时长；失败返回非零退出码。输出目录必须在 Git 工作区之外。命令只生成本地文件，不上传，也不负责内容发布。生成式视频与语音可由部署方在独立步骤配置。

## 独立 HTML 页面

依赖 Chromium、Playwright 配套的 FFmpeg 录制组件，以及 PATH 中带 libx264 的 FFmpeg。下面的命令从仓库根目录运行。示例中的相对输出路径指向仓库的同级目录。

```sh
uv sync --frozen
uv run playwright install chromium ffmpeg
uv run ai-ops materials capture page demo.html --output-dir ../local-renders --seconds 4 --click "#change"
```

可用以下合成页面创建 UTF-8 编码的 demo.html：

```html
<!doctype html><html lang="en"><meta charset="utf-8">
<body style="background:navy;color:white">
<button id="change" onclick="document.body.style.background='green'">Change color</button>
</body></html>
```

默认画幅为 1280×720，竖屏可设置 `--width 720 --height 1280`。已安装 Chrome 的宿主可只安装 Playwright 的 ffmpeg 组件并传 `--channel chrome`。Linux/WSL 中若缺 Chromium 系统库，按 Playwright 的 Linux 安装说明补齐。每轮使用临时浏览器上下文和自包含 HTML；该模式采集页面画面，不录系统声音、麦克风或其他窗口。HTML 只使用可信本地文件，所需样式和图片内联。

## 原生窗口或带声音的实操

在图形宿主安装 [OBS Studio](https://obsproject.com/)，在专用场景中选择要录的窗口和音轨。macOS 按系统提示授权所需的录屏权限，Linux 桌面按会话选择 PipeWire 或窗口来源。选好场景后重新启动回放缓存，等缓存中全是目标场景，再发起保存；自动检查当前场景不能证明历史缓存里有哪些画面。打开 OBS 内置的带密码 WebSocket，在本地设置 OBS_WEBSOCKET_PASSWORD。默认连接回环地址 4455，按需要用环境变量 OBS_WEBSOCKET_HOST 和 OBS_WEBSOCKET_PORT 指定已授权的宿主服务。

```sh
uv run --with obsws-python ai-ops materials capture replay --scene Demo --output-dir ../local-renders
```

Windows 原生运行时直接读取 OBS 返回的文件。代码运行在 WSL 且画面来自 Windows 应用时，把 OBS 放在 Windows，使用已配置的宿主连接，并显式映射同一回放目录。例如：

```sh
uv run --with obsws-python ai-ops materials capture replay --scene Demo --host-dir 'C:\Media\Replays' --mounted-dir /mnt/c/Media/Replays --output-dir ../local-renders
```

同一 OBS 实例的保存任务应串行执行，并使用唯一回放文件名。如果保存超时，先检查 OBS 的实际回放文件再决定是否重试。该命令不会启动直播、切换场景、清空或停止现有录制。OBS 原片保留在宿主；输出 MP4 单独保存。

## 验收与公开交付

在本地打开生成的 MP4 并确认操作前后的画面。可用 FFmpeg 完整解码，用 ffprobe 核对视频尺寸、时长和预期音轨。仅以合成夹具记录可公开的复现步骤。发布代码前从干净检出逐文件允许列表暂存，审查差异、文档、提交身份及 PR 正文，运行凭证和私有标识扫描；不要发布机器配置、私有端点、素材、录屏或运行日志。实际渠道回执和部署配置由各自运行环境单独保存。
