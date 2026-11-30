import { GitHubAccountPanel } from "@/components/github-account"
import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Plus } from "lucide-react"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { CategoryBadge } from "@/components/topics/category-badge"
import { CreateAccountForm } from "@/components/accounts/create-account-form"
import { creatorChannel, creatorChannels } from "@/lib/creator-channels"
import { QueryError } from "@/components/query-error"

const healthNames: Record<string, string> = { healthy: "正常", degraded: "受限", banned: "已封禁", expired: "已过期", unknown: "待探活" }
const HEALTH_VARIANT: Record<string, "default" | "secondary" | "outline" | "destructive"> = {
  healthy: "default",
  degraded: "secondary",
  banned: "destructive",
  expired: "destructive",
  unknown: "outline",
}

export default function Accounts() {
  const client = useQueryClient()
  const refresh = async () => {
    await Promise.all([client.invalidateQueries({queryKey: ["accounts"]}), client.invalidateQueries({queryKey: ["news-desk"]})])
  }
  const probe = useMutation({mutationFn: () => api.checkAccounts(topicId), onSuccess: refresh})
  const login = useMutation({mutationFn: api.loginAccount, onSuccess: refresh})
  const options = useQuery({queryKey: ["news-login-options"], queryFn: api.newsLoginOptions})
  const [loginPlatform, setLoginPlatform] = useState<string>()
  const { topicId } = useTopicFilter()
  const { data, isLoading, error } = useQuery({
    queryKey: ["accounts", { topic_id: topicId ?? null }],
    queryFn: () => api.accounts(topicId),
  })
  const topicsQ = useQuery({ queryKey: ["topics"], queryFn: () => api.topics() })
  const topicMap = new Map(topicsQ.data?.map((t) => [t.id, t]) ?? [])
  const currentTopic = topicId ? topicMap.get(topicId) : null
  const [open, setOpen] = useState(false)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-2xl font-bold">账号</h1>
          {currentTopic && (
            <p className="text-muted-foreground text-sm">
              当前过滤：{currentTopic.name}{" "}
              <CategoryBadge category={currentTopic.category} className="ml-1" />
            </p>
          )}
        </div>
        <div className="ml-auto"><Button variant="outline" disabled={probe.isPending || login.isPending} onClick={() => probe.mutate()}>{probe.isPending ? "探活中…" : topicId ? "检查本项目账号" : "检查全部账号"}</Button></div>
        <Dialog open={open} onOpenChange={next => { if (!next) setLoginPlatform(undefined); setOpen(next) }}>
          <DialogTrigger asChild>
            <Button>
              <Plus className="size-4" /> 新建账号
            </Button>
          </DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{loginPlatform ? "连接" + creatorChannel(loginPlatform)?.name : "新建账号"}</DialogTitle>
              <DialogDescription>
                {loginPlatform ? "登记后，本机会弹出平台登录窗口。可修改昵称以区分账号。" : "选择平台和账号所属专题。"}
              </DialogDescription>
            </DialogHeader>
            <CreateAccountForm
              key={loginPlatform ?? "new"}
              loginPlatform={loginPlatform}
              defaultTopicId={topicId}
              onCreated={id => { setOpen(false); if (loginPlatform) login.mutate(id); setLoginPlatform(undefined) }}
              onCancel={() => {setOpen(false); setLoginPlatform(undefined)}}
            />
          </DialogContent>
        </Dialog>
      </div>

      <GitHubAccountPanel topicId={topicId}/>
      <Card><CardHeader><CardTitle>平台授权入口</CardTitle></CardHeader>
        <CardContent className="space-y-4"><p className="text-sm text-muted-foreground">本地出稿可直接使用。准备发到哪个平台，就用对应账号登录哪个创作台。点「连接本机账号」时，请在这台电脑弹出的窗口里完成授权。</p>
          <div className="grid gap-3 md:grid-cols-2">{Object.entries(creatorChannels).map(([key, channel]) => {
            const mode = options.data?.[key]
            const accounts = (data ?? []).filter(a => a.platform === key)
            return <section key={key} className="flex flex-col items-start gap-2 rounded-lg border p-4">
              <h2 className="font-semibold">{channel.name}</h2>
              <p className="text-sm text-muted-foreground">{channel.auth}</p>
              {mode && <p className="text-sm">{mode.method === "official" ? "本机交付素材，在创作台完成上传。" : mode.method === "browser" ? "支持连接本机账号。" : "已有适配器，可在下方账号列表验证凭证。"}{mode.reviewed_delivery === "draft" ? "获批后可保存至草稿箱。" : mode.reviewed_delivery === "submit" ? "已启用审核排程通道。" : "可导出素材包。"}{mode.metrics ? "有回采接口，需实际发布记录验证。" : "当前接入路径尚无自动数据回采。"}</p>}
              <div className="mt-auto flex flex-wrap gap-2 pt-1"><Button asChild size="sm" variant="outline"><a href={channel.url} target="_blank" rel="noreferrer">{channel.entry}</a></Button>
                {mode?.method === "browser" && data && accounts.length <= 1 && <Button size="sm" disabled={login.isPending || probe.isPending} onClick={() => {
                  if (accounts.length) login.mutate(accounts[0].id)
                  else {setLoginPlatform(key); setOpen(true)}
                }}>{accounts[0] ? "登录 · " + accounts[0].nickname : "连接本机账号"}</Button>}
              </div></section>
          })}</div>
          <QueryError error={options.error}/></CardContent></Card>
      {login.isPending && <p role="status" className="text-sm">正在等待账号 #{login.variables} 完成平台登录…</p>}
      <QueryError error={login.error || probe.error}/>
      {probe.data && <p role="status" className="text-sm text-muted-foreground">本次探活取得 {probe.data.count} 个账号的结果。</p>}
      {login.data && <p role="status" className="text-sm text-muted-foreground">账号 #{login.data} 登录验证成功。</p>}
      <Card>
        <CardHeader>
          <CardTitle>账号列表（{data?.length ?? 0}）</CardTitle>
        </CardHeader>
        <CardContent>
          {error ? (
            <QueryError error={error} />
          ) : isLoading ? (
            <p className="text-sm text-muted-foreground">加载中...</p>
          ) : data && data.length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>ID</TableHead>
                  <TableHead>平台</TableHead>
                  <TableHead>昵称</TableHead>
                  <TableHead>专题</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead className="text-right">日配额</TableHead>
                  <TableHead>上次发布</TableHead>
                  <TableHead>登录管理</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.map((a) => {
                  const t = a.topic_id ? topicMap.get(a.topic_id) : null
                  return (
                    <TableRow key={a.id}>
                      <TableCell className="font-mono text-xs">{a.id}</TableCell>
                      <TableCell>
                        <Badge variant="outline">{a.platform}</Badge>
                      </TableCell>
                      <TableCell className="font-medium">{a.nickname}<div className="text-xs text-muted-foreground">{a.profile?.platform_identifier || a.profile?.external_account_id || "未登记平台标识"}</div></TableCell>
                      <TableCell>
                        {t ? (
                          <span className="inline-flex items-center gap-1">
                            <span className="text-sm">{t.name}</span>
                            <CategoryBadge category={t.category} />
                          </span>
                        ) : (
                          <span className="text-muted-foreground text-xs">—</span>
                        )}
                      </TableCell>
                      <TableCell>
                        <Badge variant={HEALTH_VARIANT[a.health] ?? "outline"}>
                          {healthNames[a.health] ?? a.health}
                        </Badge>
                        {a.last_health_check_at && <div className="mt-1 text-xs text-muted-foreground">{new Date(/Z$|[+-]\d{2}:\d{2}$/.test(a.last_health_check_at) ? a.last_health_check_at : a.last_health_check_at + "Z").toLocaleString("zh-CN")}</div>}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {a.daily_quota}
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {a.last_publish_at
                          ? new Date(a.last_publish_at).toLocaleString("zh-CN")
                          : "—"}
                      </TableCell>
                      <TableCell>{options.data?.[a.platform]?.method === "official" && creatorChannel(a.platform) ? <a href={creatorChannel(a.platform)?.url} target="_blank" rel="noreferrer" className="underline">去创作台登录</a> : options.data?.[a.platform] && options.data[a.platform].method !== "official" ? <Button size="sm" variant="outline" disabled={login.isPending || probe.isPending} onClick={() => login.mutate(a.id)}>
                        {login.isPending && login.variables === a.id ? "等待登录…" : "验证或登录"}</Button> : "待配置通道"}</TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          ) : (
            <p className="text-sm text-muted-foreground">
              还没有账号{currentTopic ? `（专题：${currentTopic.name}）` : ""}。
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
