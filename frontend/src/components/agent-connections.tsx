import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Cable, ChevronDown, KeyRound, RefreshCw, ShieldCheck } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { QueryError } from "@/components/query-error"
import { post, request } from "@/lib/api"

const labels = { read: "读稿和文风", create: "新建草稿", revise: "提修改建议",
  model: "允许按需调用工作台模型（使用工作台额度）", publish_wechat: "允许直接公开发表到本项目的公众号（不群发）",
  remote: "允许云端 Agent 远程连接" }
type Permission = keyof typeof labels
const basicPermissions = ["read", "create", "revise"] as const
const extendedPermissions = ["model", "publish_wechat", "remote"] as const
type Connection = { id: number; name: string; topic_id: number; permissions: Permission[]; revoked: boolean }
type Credentials = Connection & { command: string; token: string; remote_url: string | null }
type Pilot = { remote_url: string | null; connections: number; connected: number; drafting_connections: number
  drafts: number; suggestions: number; adopted: number; model_writes: number; mature_connections: number; returned_within_week: number }
type Format = "codex" | "codex-private" | "json" | "remote"
type Project = {id: number; name: string}
type WechatAccount = {account_id: number; name: string; detail: string}

function WechatCredentials({ base }: { base: string }) {
  const [open, setOpen] = useState(false)
  const [id, select] = useState("")
  const [appid, setAppid] = useState("")
  const [secret, setSecret] = useState("")
  const accounts = useQuery({ queryKey: [base, "wechat-accounts"], enabled: open,
    queryFn: () => request<{accounts: WechatAccount[]}>(base + "/wechat-accounts") })
  const account = accounts.data?.accounts.find(a => String(a.account_id) === id)
  const save = useMutation({
    mutationFn: () => request(base + `/wechat-accounts/${id}/credentials`, {
      method: "PUT", body: JSON.stringify({appid: appid.trim(), secret: secret.trim()}),
    }),
    onSuccess: () => { setSecret(""); void accounts.refetch() },
  })
  return <details className="settings-disclosure connection-section" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary><KeyRound/>配置公众号发表接口<ChevronDown/></summary>
    <form className="settings-form disclosure-body" onSubmit={e=>{e.preventDefault(); save.mutate()}}>
      {accounts.data?.accounts.length === 0 && <p className="settings-note">请先在账号管理为本项目添加公众号。</p>}
      <Label htmlFor="public-account">公众号</Label>
      <FieldSelect id="public-account" value={id} placeholder="选择本项目的公众号" disabled={save.isPending}
        onValueChange={v=>{select(v); setAppid(""); setSecret(""); save.reset()}}>
        {accounts.data?.accounts.map(a=><SelectItem key={a.account_id} value={String(a.account_id)}>{a.name} · #{a.account_id}</SelectItem>)}
      </FieldSelect>
      {account && <><p className="settings-note">{account.detail}</p>
        <label>AppID<Input value={appid} maxLength={128} autoComplete="off" onChange={e=>setAppid(e.target.value)}/></label>
        <label>AppSecret<Input type="password" maxLength={256} autoComplete="new-password" value={secret} onChange={e=>setSecret(e.target.value)}/></label>
        <Button disabled={!appid.trim() || !secret.trim() || save.isPending}>保存发表凭据</Button>
        {save.isSuccess && <p role="status">发表凭据已保存。</p>}</>}
      <QueryError error={accounts.error || save.error}/>
    </form>
  </details>
}

function clientConfig(grant: Credentials, format: Format) {
  const origin = window.location.origin
  if (format === "remote") return `[mcp_servers.creator_workspace]\nurl = ${JSON.stringify(grant.remote_url)}\nbearer_token_env_var = "AI_OPS_TOKEN"`
  const modelTools = grant.permissions.includes("model") ? [
    ...(grant.permissions.includes("create") ? ["generate_draft"] : []),
    ...(grant.permissions.includes("revise") ? ["optimize_draft"] : []),
  ].join(",") : ""
  const env = { AI_OPS_URL: origin, AI_OPS_MCP_PROFILE: "creator",
    ...(grant.permissions.includes("publish_wechat") ? { AI_OPS_MCP_WECHAT_PUBLISH: "1" } : {}),
    ...(modelTools ? { AI_OPS_MCP_WORKSPACE_MODEL: modelTools } : {}) }
  if (format === "json") return JSON.stringify({ mcpServers: { creator_workspace: {
    command: grant.command, env: { ...env, AI_OPS_TOKEN: grant.token },
  } } }, null, 2)
  const privateConfig = format === "codex-private"
  const inherit = privateConfig ? "" : 'env_vars = ["AI_OPS_TOKEN"]\n'
  const values = privateConfig ? {...env, AI_OPS_TOKEN: grant.token} : env
  return `[mcp_servers.creator_workspace]\ncommand = ${JSON.stringify(grant.command)}\n${inherit}[mcp_servers.creator_workspace.env]\n` +
    Object.entries(values).map(([name, value]) => `${name} = ${JSON.stringify(value)}`).join("\n")
}

async function verifyRemote(grant: Credentials) {
  const url = new URL(grant.remote_url!)
  if (url.origin !== window.location.origin) throw new Error("请在已配置的远程工作台地址打开本页测试，或在 Agent 中调用 list_projects。")
  const headers = { "Content-Type": "application/json", Accept: "application/json, text/event-stream", Authorization: "Bearer " + grant.token }
  async function rpc(body: object, version?: string) {
    const response = await fetch(url, { method: "POST", credentials: "omit", redirect: "error",
      headers: { ...headers, ...(version ? { "MCP-Protocol-Version": version } : {}) },
      body: JSON.stringify({ jsonrpc: "2.0", ...body }) })
    if (!response.ok) throw new Error("远程 MCP 请求失败，请检查连接授权与地址。")
    if (response.status === 202) return null
    const reply = await response.json()
    if (reply.error) throw new Error("远程 MCP 协议验证失败。")
    return reply.result
  }
  const handshake = await rpc({ id: 1, method: "initialize", params: { protocolVersion: "2025-11-25", capabilities: {},
    clientInfo: { name: "ai-ops-workbench", version: "1" } } })
  if (typeof handshake?.protocolVersion !== "string") throw new Error("未能协商 MCP 协议版本。")
  await rpc({ method: "notifications/initialized" }, handshake.protocolVersion)
  const result = await rpc({ id: 2, method: "tools/call", params: { name: "list_projects", arguments: {} } }, handshake.protocolVersion)
  return result?.structuredContent?.projects as Project[] | undefined
}

async function verifyLocal(grant: Credentials) {
  const response = await fetch("/v1/creation/projects", { method: "POST", credentials: "omit",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + grant.token },
    body: JSON.stringify({ schema_version: 1 }) })
  if (!response.ok) throw new Error("连接验证失败，请检查授权状态")
  const data = await response.json() as {projects: Project[]}
  return data.projects
}

export function AgentConnections({ topicId, projectName }: { topicId: number; projectName: string }) {
  const base = `/topics/${topicId}/agent-connections`
  const key = ["agent-connections", topicId]
  const cache = useQueryClient()
  const list = useQuery({ queryKey: key, queryFn: () => request<Connection[]>(base) })
  const pilot = useQuery({ queryKey: [...key, "pilot"], queryFn: () => request<Pilot>(base + "/pilot") })
  const [name, setName] = useState("")
  const [permissions, setPermissions] = useState<Permission[]>(["read", "create", "revise"])
  const [credentials, setCredentials] = useState<Credentials | null>(null)
  const [copyStatus, setCopyStatus] = useState("")
  const [clientFormat, setClientFormat] = useState<Format>("codex")
  const add = useMutation({
    mutationFn: async () => {
      const value = await post<Credentials>(base, { name: name.trim(), permissions })
      setCredentials(value)
      setClientFormat(value.remote_url ? "remote" : "codex-private")
    },
    onSuccess: () => { setName(""); setCopyStatus(""); test.reset(); return cache.invalidateQueries({ queryKey: key }) },
  })
  const revoke = useMutation({
    mutationFn: (id: number) => request(base + "/" + id, { method: "DELETE" }),
    onSuccess: (_, id) => {
      if (credentials?.id === id) { setCredentials(null); setCopyStatus(""); test.reset() }
      return cache.invalidateQueries({ queryKey: key })
    },
  })
  const test = useMutation({
    mutationFn: async () => {
      if (!credentials) throw new Error("请先创建连接")
      const projects = await (clientFormat === "remote" ? verifyRemote(credentials) : verifyLocal(credentials))
      const project = projects?.find(p => Number(p.id) === topicId)
      if (!project || projects?.length !== 1) throw new Error("未能确认本项目的授权范围")
      return project.name
    },
    onSuccess: () => cache.invalidateQueries({ queryKey: [...key, "pilot"] }),
  })
  function toggle(p: Permission, on: boolean) {
    const next = new Set(permissions)
    if (on) next.add(p)
    else next.delete(p)
    if (p === "revise" && on) next.add("read")
    if (p === "publish_wechat" && on) { next.add("read"); next.add("create") }
    if (!next.has("read") || !next.has("create")) next.delete("publish_wechat")
    if (p === "read" && !on) next.delete("revise")
    if (!next.has("create") && !next.has("revise")) next.delete("model")
    setPermissions([...next])
  }
  const config = credentials && clientConfig(credentials, clientFormat)
  async function copy(value: string, message: string) {
    try { await navigator.clipboard.writeText(value); setCopyStatus(message) }
    catch { setCopyStatus("剪贴板不可用，请在下方展开并手动复制。") }
  }
  function permissionOption(permission: Permission) {
    const disabled = (permission === "remote" && !pilot.data?.remote_url) ||
      (permission === "model" && !permissions.some(p => p === "create" || p === "revise"))
    return <label className="permission-option" key={permission}>
      <input type="checkbox" checked={permissions.includes(permission)} disabled={disabled}
        onChange={event => toggle(permission, event.target.checked)}/>
      <span>{labels[permission]}</span>
    </label>
  }
  return <section className="panel settings-section">
    <header><Cable aria-hidden="true"/><h2>连接我的 Agent</h2></header>
    <section className="mb-5 rounded-lg border p-4 text-sm leading-6" aria-labelledby="mcp-quickstart">
      <h3 id="mcp-quickstart" className="mb-2 font-semibold">MCP 快捷连接</h3>
      <ol className="list-decimal space-y-1.5 pl-5">
        <li><strong>创建连接。</strong> 在下方给 Agent 命名，勾选它在「{projectName}」需要的权限，点击「创建连接」。</li>
        <li><strong>复制配置。</strong> 本机 Codex 选择「个人配置，含令牌」，将配置段加入个人目录的 <code>.codex/config.toml</code>；其他本机客户端可选通用 MCP（JSON）。令牌仅在创建时显示，请在离开前保存。</li>
        <li><strong>在 Agent 中验证。</strong> 重新加载 MCP 后，向 Agent 发送「调用 creator_workspace 的 <code>list_projects</code>」。返回「{projectName}」即表示已接通本项目。</li>
      </ol>
      <details className="mt-3">
        <summary className="cursor-pointer font-medium">远程接入、公众号发表与令牌排查</summary>
        <ul className="mt-2 list-disc space-y-1.5 pl-5">
          <li>云端 Agent 需在「扩展权限」勾选远程连接。创建后将远程地址和 Bearer 令牌填入支持 Streamable HTTP 的客户端。</li>
          <li>若要发表到公众号，需勾选直接发表权限，并在「配置公众号发表接口」为目标账号配置发表凭据。只将稿件存入内容库时，勾选「新建草稿」即可。</li>
          <li>若 Agent 返回 <code>missing_token</code>，请确认启动客户端时已设置 <code>AI_OPS_TOKEN</code>，或使用含令牌的个人配置，再重新加载 MCP。</li>
        </ul>
      </details>
    </section>
    <form className="settings-form" onSubmit={e => { e.preventDefault(); add.mutate() }}>
      <div className="settings-field"><Label htmlFor="agent-name">连接名称</Label>
        <Input id="agent-name" required maxLength={128} placeholder="我的写作 Agent" value={name} onChange={e => setName(e.target.value)}/></div>
      <fieldset><legend>基础权限</legend>
        <div className="permission-grid">{basicPermissions.map(permissionOption)}</div>
      </fieldset>
      <details className="settings-disclosure"><summary><ShieldCheck/>扩展权限<ChevronDown/></summary>
        <div className="disclosure-body">
          {extendedPermissions.map(permissionOption)}
          {pilot.data && !pilot.data.remote_url && <p className="settings-note">启用远程连接时，请为工作台设置 CREATOR_MCP_PUBLIC_ORIGIN 并重启服务。本机 Agent 可直接使用 stdio。</p>}
        </div>
      </details>
      <QueryError error={add.error}/>
      <div className="settings-actions"><span className="field-hint">已选择 {permissions.length} 项权限</span>
        <Button disabled={add.isPending || !name.trim() || !permissions.some(p => p === "read" || p === "create")}>{add.isPending ? "正在创建…" : "创建连接"}</Button>
      </div>
    </form>
    {(permissions.includes("publish_wechat") || list.data?.some(c=>!c.revoked && c.permissions.includes("publish_wechat"))) &&
      <WechatCredentials base={base}/>}
    {credentials && config && <div className="connection-config">
      <strong>{credentials.name}</strong>
      <div className="grid gap-1"><Label htmlFor="agent-client-format">客户端配置</Label>
        <FieldSelect id="agent-client-format" value={clientFormat} onValueChange={v=>{setClientFormat(v as Format); setCopyStatus(""); test.reset()}}>
          <SelectItem value="codex-private">本机 Codex（个人配置，含令牌）</SelectItem>
          <SelectItem value="codex">本机 Codex（从环境读取令牌）</SelectItem><SelectItem value="json">本机通用 MCP（JSON）</SelectItem>
          {credentials.remote_url && <SelectItem value="remote">远程 Streamable HTTP</SelectItem>}
        </FieldSelect></div>
      {clientFormat === "remote" && <p>远程地址 <code className="break-all">{credentials.remote_url}</code></p>}
      <p className="settings-note">{clientFormat === "remote"
        ? "在云端 Agent 的 MCP 设置中填写远程地址，选择 Bearer 认证并粘贴专用令牌。Codex 可复制 TOML 配置，并设置 AI_OPS_TOKEN。"
        : clientFormat === "codex-private"
        ? "将这段配置保存到个人目录的 .codex/config.toml，重新连接 MCP 即可。此配置含令牌，请仅保存在个人配置中。"
        : clientFormat === "codex"
        ? "将配置加入 Codex 配置文件，把专用令牌设为启动客户端时的 AI_OPS_TOKEN 环境变量。"
        : "配置中包含此项目的专用令牌，请保存在自己的客户端。"} 离开本页前请保存令牌。</p>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" onClick={() => void copy(config, "配置已复制")}>复制{clientFormat === "json" || clientFormat === "codex-private" ? "配置（含令牌）" : "配置"}</Button>
        {clientFormat === "remote" && <Button variant="outline" onClick={() => void copy(credentials.remote_url!, "远程地址已复制")}>复制远程地址</Button>}
        {clientFormat !== "json" && <Button variant="outline" onClick={() => void copy(credentials.token, "令牌已复制")}>复制专用令牌</Button>}
        <Button variant="outline" disabled={test.isPending} onClick={() => test.mutate()}>测试连接</Button>
      </div>
      <details><summary>手动复制配置与令牌</summary><pre className="whitespace-pre-wrap break-all text-xs">{config}</pre>
        {clientFormat !== "json" && <code className="break-all text-xs">{credentials.token}</code>}</details>
      <p role="status">{copyStatus}{test.isSuccess && " 已连接至「" + test.data + "」。"}</p><QueryError error={test.error}/>
    </div>}
    <QueryError error={list.error || revoke.error}/>
    {list.data?.map(c => <div className="claim-row" key={c.id}>
      <div><strong>{c.name}</strong><small>{c.permissions.map(p=>labels[p]).join("、")}</small></div>
      {c.revoked ? <span>已撤销</span> : <Button variant="outline" disabled={revoke.isPending} onClick={()=>revoke.mutate(c.id)}>撤销连接</Button>}
    </div>)}
    <div className="connection-section connection-usage"><div className="flex flex-wrap items-center justify-between gap-2">
      <h3>项目 Agent 使用情况</h3>
      <Button variant="outline" size="sm" disabled={pilot.isFetching} onClick={() => void pilot.refetch()}><RefreshCw/>刷新统计</Button>
    </div><QueryError error={pilot.error}/>
    {pilot.data && (pilot.data.connected === 0 ? <p className="settings-note">尚无成功接通或创作记录。</p> : <>
      <p>已接通 {pilot.data.connected} 个连接，其中 {pilot.data.drafting_connections} 个已存稿。</p>
      <p>已存 {pilot.data.drafts} 篇草稿，提出 {pilot.data.suggestions} 条修改建议，作者完整采纳 {pilot.data.adopted} 条。其中工作台模型完成 {pilot.data.model_writes} 次创作。</p>
      <p className="settings-note">{pilot.data.mature_connections
        ? `接通满一周的 ${pilot.data.mature_connections} 个连接中，${pilot.data.returned_within_week} 个在首周相隔至少 24 小时再次写稿或提议。`
        : "首周复用统计等待连接满 7 天。"} 完整采纳按建议正文与网页定稿完全一致计数。</p>
    </>)}</div>
  </section>
}
