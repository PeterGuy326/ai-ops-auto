import { useState } from "react"
import { Link } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { ListFilter, SearchX } from "lucide-react"
import { api } from "@/lib/api"
import { archiveTime, platformNames } from "@/lib/article-labels"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { groupEditions } from "@/lib/article-groups"
import { QueryError } from "@/components/query-error"
import { ManuscriptTable } from "@/components/manuscript-table"
import { NewManuscript, VoiceLibrary } from "@/components/writing-library"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import desk from "@/assets/research-desk.jpg"
import "./articles.css"

const filters = [
  ["all", "全部稿件"], ["local", "本地草稿"], ["draft", "平台草稿"], ["published", "已发表"],
] as const

export default function Articles() {
  const { topicId } = useTopicFilter()
  const [platform, setPlatform] = useState("all")
  const [kind, setKind] = useState("all")
  const articles = useQuery({ queryKey: ["articles", { topic_id: topicId }], queryFn: () => api.articles(topicId) })
  const topics = useQuery({ queryKey: ["topics"], queryFn: api.topics })
  const collaboration = useQuery({queryKey:["news-collaboration",topicId], enabled:!!topicId,
    queryFn:()=>api.newsCollaboration(topicId!)})
  const project = topics.data?.find(t => t.id === topicId)
  const rows = articles.data ?? []
  const platforms = [...new Set(rows.flatMap(a => a.target_platforms))]
  const visible = rows.filter(a => {
    if (platform !== "all" && !a.target_platforms.includes(platform)) return false
    if (kind === "local") return a.status === "draft" && !a.extra?.platform_archive
    if (kind === "draft") return a.extra?.platform_archive?.kind === "draft"
    if (kind === "published") return a.status === "published" || a.publication_states?.includes("public")
    return true
  })
  if (project?.category === "backfill") {
    visible.sort((a, b) => archiveTime(b.extra?.platform_archive?.date) - archiveTime(a.extra?.platform_archive?.date))
  }
  const create = topics.isSuccess && !topics.data.length
    ? <Button asChild><Link to="/settings">创建项目</Link></Button>
    : <NewManuscript topics={topics.data ?? []} topicId={topicId}/>
  return <section className="manuscript-library">
    <header className="library-heading">
      <div><h1>内容库</h1><p>{project?.name ?? "全部项目"}{articles.isSuccess && " · "+rows.length+" 篇稿件"}</p></div>
      <div className="actions">
        {topicId && collaboration.data?.enabled && <Link to={`/team?topic=${topicId}`} className="link-button">项目协作与 GitHub</Link>}
        <VoiceLibrary articles={rows} topicId={topicId}/>
        {rows.length > 0 && create}
      </div>
    </header>
    <QueryError error={topics.error || articles.error || collaboration.error}/>
    {articles.isPending && <p role="status" className="library-loading">正在读取稿件…</p>}
    {articles.isSuccess && (rows.length === 0 ?
      <section className="library-welcome">
        <div className="welcome-copy">
          <h2>写下第一篇稿件</h2>
          <p>{topics.isSuccess && !topics.data.length ? "先创建一个项目，集中保存你的稿件。" : "从一篇原稿开始，定稿后可生成不同平台的版本。"}</p>
          {create}
        </div>
        <img className="welcome-photo" src={desk} alt=""/>
      </section> :
      <section className="library-list" aria-label="稿件列表">
        <div className="library-toolbar">
          <div role="group" aria-label="稿件状态" className="library-states">
            {filters.map(([value, label]) =>
              <button key={value} aria-pressed={kind === value} onClick={() => setKind(value)}>{label}</button>)}
          </div>
          <Select value={platform} onValueChange={setPlatform}>
            <SelectTrigger className="library-platform" aria-label="筛选平台"><ListFilter/><SelectValue/></SelectTrigger>
            <SelectContent><SelectItem value="all">全部平台</SelectItem>
              {platforms.map(key => <SelectItem key={key} value={key}>{platformNames[key] ?? key}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        {visible.length ? <ManuscriptTable groups={groupEditions(visible)} library/> :
          <div className="library-no-results"><SearchX aria-hidden="true"/><h2>没有符合条件的稿件</h2>
            <Button variant="outline" onClick={() => { setKind("all"); setPlatform("all") }}>清除筛选</Button></div>}
      </section>)}
  </section>
}
