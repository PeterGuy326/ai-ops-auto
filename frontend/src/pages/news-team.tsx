import { GitHubAccountPanel } from "@/components/github-account"
import { ArticleCover } from "@/components/article-cover"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link, Navigate } from "react-router-dom"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"
import { api } from "@/lib/api"

const statusLabels: Record<string, string> = {
  awaiting_reply: "待你确认", approved: "已同意，待出稿", skipped: "已跳过",
  not_sent: "待送审", delivery_uncertain: "送审回执待核验",
}
const editions: Record<string, string> = { wechat: "公众号", zhihu: "知乎", xhs: "小红书图文", video: "讲解视频", github: "GitHub Pages" }
const linkStyle = "text-sm font-medium underline underline-offset-4"

export default function NewsTeam() {
  const {topicId} = useTopicFilter()
  const client = useQueryClient()
  const query = useQuery({ queryKey: ["news-team",topicId], queryFn: () => topicId ? api.projectTeam(topicId) : api.newsTeam() })
  const sync = useMutation({
    mutationFn: async () => {
      if (topicId) await api.syncProjectHandoffs(topicId)
      else await api.syncTeam()
    },
    onSuccess: () => {
      void client.invalidateQueries({queryKey:["news-team",topicId]})
      void client.invalidateQueries({ queryKey: ["topics"] })
    },
  })
  const team = query.data?.team
  if (topicId && query.data && !team) return <Navigate replace to={`/news?topic=${topicId}&section=team`}/>
  return <section className="mx-auto max-w-5xl space-y-6">
    <header className="flex flex-wrap items-center justify-between gap-4">
      <div><h1 className="text-2xl font-semibold tracking-tight">{team?.name ?? "AI 商业本体论"}</h1>
        {team && <p className="mt-1 text-sm text-muted-foreground">最近同步 Orca 交接 · {new Date(team.synced_at).toLocaleString("zh-CN")}</p>}
      </div>
      {topicId && <Link className={linkStyle} to={`/news?topic=${topicId}&section=team`}>管理本项目的协作绑定</Link>}
      <Button variant="outline" disabled={sync.isPending} onClick={() => sync.mutate()}>{sync.isPending ? "同步中…" : "同步 Orca 交接"}</Button>
    </header>
    <QueryError error={query.error || sync.error}/>
    {query.isPending && <p>正在读取专题…</p>}
    {query.data && !team && <p>点击「同步 Orca 交接」，将本机工作群关联到平台专题。</p>}
    {team && <>
      <section aria-label="工作群成员" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {team.members.map(m => <div key={m.name} className="rounded-xl border bg-card p-4">
          <h2 className="font-semibold">{m.name}{m.paused && "（已暂停）"}</h2>
          <p className="mt-1 text-sm text-muted-foreground">{m.role}</p>
        </div>)}
      </section>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-semibold">选题与研究交接</h2>
        <div className="flex gap-4">
          <Link to={`/articles?topic=${team.topic_id}`} className={linkStyle}>专题稿件</Link>
          <Link to={`/topics/${team.topic_id}`} className={linkStyle}>专题详情</Link>
        </div>
      </div>
      {query.data?.items.length === 0 && <p className="text-muted-foreground">群里的新选题送审后会出现在这里。</p>}
      {query.data?.items.map(p => {
        const drafts = Object.entries(p.drafts)
        const coverId = p.drafts.wechat ?? drafts[0]?.[1]
        return <article key={p.code} className="overflow-hidden rounded-xl border bg-card">
          {coverId && <Link to={`/articles/${coverId}?topic=${team.topic_id}`} className="block">
            <ArticleCover id={coverId} title={p.title} className="aspect-[3/1] max-sm:aspect-video"/>
          </Link>}
          <div className="space-y-4 p-5">
          <header className="space-y-2"><div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm text-muted-foreground">{p.source} · <code>{p.code}</code></span>
            <span className="rounded-full bg-secondary px-3 py-1 text-xs font-medium">{drafts.length ? "已入草稿库" : statusLabels[p.status] ?? p.status}</span>
          </div><h3 className="text-lg font-semibold">{p.title}</h3>
          <a className={linkStyle} href={p.url} target="_blank" rel="noreferrer">查看来源原文</a></header>
          {p.github_target && <p className="text-sm">含 GitHub Pages 技术手记 · {p.github_target}</p>}
          {p.brief && <div><h4 className="font-medium">送审说明</h4><p className="mt-1 whitespace-pre-wrap text-sm leading-6">{p.brief}</p></div>}
          {Object.entries(p.research).map(([author, note]) => <div key={author}>
            <h4 className="font-medium">{author}</h4>
            <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-6">{note}</p>
          </div>)}
          {p.status === "awaiting_reply" && <p className="border-t pt-3 text-sm">在 Orca「科技选题」Home {p.card_number ? <>打开事项 #{p.card_number}，点「同意」或「不同意」。也可</> : null}回复 <code>同意 {p.code}</code> 或 <code>跳过 {p.code}</code>。</p>}
          {drafts.length > 0 && <div className="flex flex-wrap gap-4 border-t pt-3">{drafts.map(([edition, id]) => <Link key={edition} className={linkStyle} to={`/articles/${id}?topic=${team.topic_id}`}>{editions[edition] ?? edition} #{id}</Link>)}</div>}
          </div>
        </article>
      })}
      <GitHubAccountPanel topicId={team.topic_id}/>
    </>}
  </section>
}
