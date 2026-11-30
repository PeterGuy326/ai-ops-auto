import { Link } from "react-router-dom"
import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { archiveTime, platformNames } from "@/lib/article-labels"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { groupEditions } from "@/lib/article-groups"
import { QueryError } from "@/components/query-error"
import { ManuscriptTable } from "@/components/manuscript-table"

import { WritingLibrary } from "@/components/writing-library"

export default function Articles() {
  const { topicId } = useTopicFilter()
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
  return <section className="space-y-5">
    <div className="page-heading"><div><h1>内容库</h1><p className="subtitle">{topicMap.get(topicId ?? 0) ?? "全部项目"} · {visible?.length ?? 0} 篇稿件</p></div>
      <WritingLibrary articles={articles.data ?? []} topics={topics.data ?? []} topicId={topicId}/></div>
    <section className="panel"><div className="filters items-center py-3">
      {topics.data?.some(t => t.id === topicId && t.name === "AI 商业本体论") && <Link to="/team" className="link-button">AI 商业本体论选题</Link>}
      <select aria-label="筛选平台" className="rounded-md border bg-background px-2 py-1 text-sm" value={platform} onChange={e => setPlatform(e.target.value)}>
        <option value="">全部平台</option>{platforms.map(p => <option key={p} value={p}>{platformNames[p] ?? p}</option>)}
      </select>
      <select aria-label="筛选稿件状态" className="rounded-md border bg-background px-2 py-1 text-sm" value={kind} onChange={e => setKind(e.target.value)}>
        <option value="">全部状态</option><option value="published">已发表</option><option value="draft">平台草稿</option><option value="local">本地草稿</option>
      </select>
    </div>
    {articles.error ? <QueryError error={articles.error}/> : articles.isPending ? <p>正在读取稿件…</p> :
      !visible?.length ? <p className="text-muted-foreground">当前筛选下暂无稿件。</p> :
      <ManuscriptTable groups={groupEditions(visible)} library/>}</section>
  </section>
}
