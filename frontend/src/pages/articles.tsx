import { Link, useLocation } from "react-router-dom"
import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { archiveTime, articleStatus, hasCover, platformNames, typeNames } from "@/lib/article-labels"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { groupEditions } from "@/lib/article-groups"
import { Badge } from "@/components/ui/badge"
import { QueryError } from "@/components/query-error"
import { ArticleCover } from "@/components/article-cover"

import { PlatformWorkLinks } from "@/components/platform-work-links"
import { WritingLibrary } from "@/components/writing-library"

export default function Articles() {
  const { topicId } = useTopicFilter()
  const { search } = useLocation()
  const [platform, setPlatform] = useState("")
  const [kind, setKind] = useState("")
  const articles = useQuery({ queryKey: ["articles", { topic_id: topicId }], queryFn: () => api.articles(topicId) })
  const topics = useQuery({ queryKey: ["topics"], queryFn: api.topics })
  const topicMap = new Map(topics.data?.map(t => [t.id, t.name]))
  const platforms = [...new Set(articles.data?.flatMap(a => a.target_platforms))]
  const visible = articles.data?.filter(a => (!platform || a.target_platforms.includes(platform)) &&
    (!kind || (kind === "local" ? a.status === "draft" && !a.extra?.platform_archive :
      kind === "draft" ? a.extra?.platform_archive?.kind === "draft" : a.status === "published")))
  if (topics.data?.some(t => t.id === topicId && t.category === "backfill")) {
    visible?.sort((a, b) => archiveTime(b.extra?.platform_archive?.date) - archiveTime(a.extra?.platform_archive?.date))
  }
  return <section className="mx-auto max-w-6xl space-y-5">
    <div className="flex flex-wrap items-baseline gap-3">
      <h1 className="text-2xl font-semibold tracking-tight">文章库</h1>
      {visible && <span className="text-sm text-muted-foreground">{visible.length} 篇</span>}
      {topics.data?.some(t => t.id === topicId && t.name === "AI 商业本体论") && <Link to="/team" className="ml-auto text-sm underline underline-offset-4">查看 AI 商业本体论选题</Link>}
    </div>
    <WritingLibrary articles={articles.data ?? []} topics={topics.data ?? []} topicId={topicId}/>
    <div className="flex flex-wrap gap-2">
      <select aria-label="筛选平台" className="rounded-md border bg-background px-2 py-1 text-sm" value={platform} onChange={e => setPlatform(e.target.value)}>
        <option value="">全部平台</option>{platforms.map(p => <option key={p} value={p}>{platformNames[p] ?? p}</option>)}
      </select>
      <select aria-label="筛选稿件状态" className="rounded-md border bg-background px-2 py-1 text-sm" value={kind} onChange={e => setKind(e.target.value)}>
        <option value="">全部状态</option><option value="published">已发表</option><option value="draft">平台草稿</option><option value="local">本地草稿</option>
      </select>
    </div>
    {articles.error ? <QueryError error={articles.error}/> : articles.isPending ? <p>正在读取稿件…</p> :
      !visible?.length ? <p className="text-muted-foreground">当前筛选下暂无稿件。</p> :
      <div className="grid items-start gap-5 md:grid-cols-2 xl:grid-cols-3">
        {groupEditions(visible).map((group, index) => {
          const lead = group[0]
          return <article key={lead.id} aria-label={lead.title} className="overflow-hidden rounded-xl border bg-card">
            {hasCover(lead) && <Link to={`/articles/${lead.id}${search}`} className="block focus-visible:ring-2 focus-visible:ring-inset">
              <ArticleCover id={lead.id} title={lead.title} priority={index < 3} className="aspect-video"/>
            </Link>}
            <div className="px-4 pb-2 pt-3">
              <div className="mb-1 flex items-baseline justify-between gap-2 text-xs text-muted-foreground">
                <span>{topicMap.get(lead.topic_id)}</span>
                {group.length > 1 && <span>{group.length} 份平台稿</span>}
              </div>
              <ul className="divide-y">{group.map(a => <li key={a.id} className="py-3">
                <div className="mb-1.5 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span>{a.target_platforms.map(p => platformNames[p] ?? p).join("、") || typeNames[a.content_type]} · {archiveTime(a.extra?.platform_archive?.date)
                    ? new Date(archiveTime(a.extra.platform_archive?.date)).toLocaleDateString("zh-CN") : `#${a.id}`}</span>
                  <Badge variant="secondary">{articleStatus(a)}</Badge>
                </div>
                <Link to={`/articles/${a.id}${search}`} className={`leading-snug hover:underline focus-visible:underline ${a.id === lead.id ? "text-lg font-semibold" : "text-sm font-medium"}`}>{a.title}</Link>
                <PlatformWorkLinks article={a}/>
                {a.scheduled_at && <p className="mt-1 text-xs text-muted-foreground">排程 {new Date(a.scheduled_at).toLocaleString("zh-CN")}</p>}
              </li>)}</ul>
            </div>
          </article>
        })}
      </div>}
  </section>
}
