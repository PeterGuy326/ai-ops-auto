import { useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { QueryError } from "@/components/query-error"
import { api, type NewsDesk } from "@/lib/api"

const panel = "space-y-4 rounded-xl border bg-card p-5"
const heading = "text-lg font-semibold"
const subtle = "text-sm text-muted-foreground"

export function SubscriptionSources({ feeds, stamp, topicId }: { feeds: NewsDesk["feeds"]; stamp: (date: string) => string; topicId?: number }) {
  const client = useQueryClient()
  const [name, setName] = useState("")
  const [url, setUrl] = useState("")
  const add = useMutation({
    mutationFn: (source: {name:string;url:string}) => api.addNewsSource(source, topicId),
    onSuccess: () => {
      setName("")
      setUrl("")
      return client.invalidateQueries({ queryKey: ["news-desk",topicId] })
    },
  })
  const toggle = useMutation({
    mutationFn: (source: {name:string;enabled:boolean}) => api.setNewsSourceEnabled(source, topicId),
    onSuccess: () => client.invalidateQueries({ queryKey: ["news-desk",topicId] }),
  })
  const busy = add.isPending || toggle.isPending

  return <section className={panel} aria-labelledby="news-sources-heading">
    <h2 id="news-sources-heading" className={heading}>订阅来源</h2>
    {!topicId && <p className={subtle}>旧科技热点账本</p>}
    {topicId && !feeds.length && <p className={subtle}>本项目还没有订阅来源。</p>}
    <ul className="divide-y">
      {feeds.map(feed => {
        const action = feed.enabled ? "暂停" : "恢复"
        const editing = toggle.variables?.name === feed.name
        return <li key={feed.name} className="space-y-1 py-3 first:pt-0">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <strong className="break-all">{feed.name}</strong>
              <p className="break-all text-sm text-muted-foreground">{feed.url}</p>
            </div>
            <Button variant="outline" size="sm" className="min-h-11 sm:min-h-8" disabled={busy}
              aria-label={`${action}订阅 ${feed.name}`}
              onClick={() => {
                add.reset()
                toggle.mutate({ name: feed.name, enabled: !feed.enabled })
              }}>
              {editing && toggle.isPending ? "处理中…" : action}
            </Button>
          </div>
          <p className={subtle}>{feed.enabled ? "已启用" : "已暂停"} · {feed.count} 条 · {feed.last_check ? stamp(feed.last_check) + " 检查" : "等待首次检查"}{feed.last_error && " · " + feed.last_error}</p>
          {editing && <QueryError error={toggle.error}/>}
        </li>
      })}
    </ul>
    {toggle.isSuccess && <p role="status" className={subtle}>已{toggle.data.enabled ? "恢复" : "暂停"}「{toggle.data.name}」。</p>}
    <form className="space-y-3 border-t pt-4" onSubmit={event => {
      event.preventDefault()
      if (busy) return
      toggle.reset()
      add.mutate({ name: name.trim(), url: url.trim() })
    }}>
      <label className="grid gap-1.5 text-sm font-medium">订阅名称
        <Input required pattern=".*\S.*" title="请输入订阅名称" value={name} disabled={busy}
          onChange={event => setName(event.target.value)}/>
      </label>
      <label className="grid gap-1.5 text-sm font-medium">RSS / Atom 地址（HTTPS）
        <Input required type="url" pattern="[Hh][Tt][Tt][Pp][Ss]://.+" title="请输入 HTTPS 订阅地址"
          placeholder="https://example.com/feed.xml" value={url} disabled={busy}
          onChange={event => setUrl(event.target.value)}/>
      </label>
      <Button type="submit" className="min-h-11 sm:min-h-9" disabled={busy}>{add.isPending ? "正在验证订阅…" : "添加订阅"}</Button>
      <QueryError error={add.error}/>
      {add.isSuccess && <p role="status" className={subtle}>已启用「{add.data.name}」，下次抓取时检查。</p>}
    </form>
  </section>
}
