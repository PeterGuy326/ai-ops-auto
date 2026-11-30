# ai-ops-auto React console

这是 `ai-ops-auto` 的 React + TypeScript 运营台开发工程。它与 FastAPI 后端分开构建；
后端自带的 `/ui` 服务端页面不需要本目录。

## 在本机打开文章管理页

在项目根目录运行 `(cd frontend && npm ci && npm run build)`，然后运行 `.venv/bin/ai-ops serve --host 127.0.0.1 --desktop-login`。Windows 和 WSL 浏览器都可以打开 <http://127.0.0.1:8000/admin/#/articles>。本机浏览器会自动登录和续期。桌面快捷方式已带上此参数。服务端使用已配置的 `API_KEY` 签名，常规 `serve` 启动仍需凭据。

点击稿件标题查看正文、图卡或视频。在草稿详情中点击“编辑草稿”可以修改标题和正文，保存后写入本地文章库。已审核稿件只读。图卡及视频展示已生成的文件，编辑文字后需要另外重新制作才能同步画面和旁白。

## Local development

先在仓库根目录启动 API：

```bash
source .venv/bin/activate
ai-ops serve
```

再启动前端：

```bash
cd frontend
npm ci
npm run dev
```

Vite 开发服务器将 `/admin/session` 和 `/admin/api/*` 代理到本机 8000 端口。使用其他后端时，把这两个路径代理到同一个服务。

前端请求失败时必须显式报错，不得用 mock 数据伪造查询或写入成功。这是运营控制面的数据真实性边界。

## Checks

```bash
npm run lint
npm run build
```

CI 使用 `npm ci` 从 `package-lock.json` 安装，然后执行上述两个命令。

## Production boundary

`npm run build` 将静态产物写入 `frontend/dist`。当前根目录 Dockerfile **不包含** React 构建产物；
部署时需要把 `dist` 交给静态托管/反向代理，或单独构建前端镜像。

管理页通过 `POST /admin/session` 换取签名的 HttpOnly 会话。浏览器读写使用同源 `/admin/api/*`，写请求还会校验会话绑定的 CSRF 令牌。

不要把 API key 烘焙进 `VITE_*` 变量：Vite 变量会进入浏览器可见的 JavaScript。
对外部署应由同源反向代理处理 TLS 与鉴权边界。
