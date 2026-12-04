import { Link, Navigate } from "react-router-dom"
import { ArrowRight, ChevronRight, Pencil, Plus, Users } from "lucide-react"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { hasCover } from "@/lib/article-labels"
import { ArticleCover } from "@/components/article-cover"
import { ProjectSeries } from "@/components/project-series"
import { ProjectAutomationSummary } from "@/components/project-automation-summary"
import { ProjectCalendar } from "@/components/project-calendar"
import { WorkspaceTasks } from "@/components/workspace-tasks"
import { ManuscriptTable } from "@/components/manuscript-table"
import { ManuscriptForm } from "@/components/writing-library"
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { QueryError } from "@/components/query-error"

export default function Workspace() {
  const {topicId} = useTopicFilter()
  const topics = useQuery({queryKey:["topics"],queryFn:api.topics})
  const project = topics.data?.find(t=>t.id===topicId)
  const articles = useQuery({queryKey:["articles",{topic_id:topicId}],queryFn:()=>api.articles(topicId),enabled:!!project})
  if (topics.isSuccess && topicId !== null && !project) return <section className="panel settings-section">
    <h1>找不到所选项目</h1><Link className="link-button" to="/settings">选择创作项目</Link>
  </section>
  if (topics.isSuccess && topics.data.length === 0) return <section className="mx-auto max-w-2xl">
    <header className="page-heading"><h1>写第一篇原稿</h1></header>
    <div className="panel settings-section"><ManuscriptForm topics={[]} firstDraft/></div>
  </section>
  if (topics.isSuccess && !project) return <Navigate replace to={"/workspace?topic="+topics.data[0].id}/>
  if (!project) return <><QueryError error={topics.error}/>{topics.isPending && "正在载入项目…"}</>
  const rows = [...(articles.data ?? [])].sort((a,b)=>b.updated_at.localeCompare(a.updated_at))
  const feature = rows.find(a=>a.status==="draft" && !a.extra?.platform_archive) ?? rows[0]
  const suffix = "?topic="+project.id
  const detail = (id:number)=>"/articles/"+id+suffix
  const compose = <Dialog><DialogTrigger asChild><button className="btn primary"><Plus/>新建稿件</button></DialogTrigger><DialogContent className="studio-dialog" aria-describedby={undefined}><DialogTitle>新建稿件</DialogTitle><ManuscriptForm topics={[project]} topicId={project.id}/></DialogContent></Dialog>
  return <><div className="page-heading"><div><h1>工作台</h1><p className="subtitle">{new Date().toLocaleDateString("zh-CN",{month:"long",day:"numeric",weekday:"long"})}</p></div><div className="actions"><Link className="btn" to={"/accounts"+suffix}><Users/>账号管理</Link>{feature && compose}</div></div>
    <WorkspaceTasks topicId={project.id}/>
    <QueryError error={articles.error}/><div className="featured-grid"><section className={"cover "+(feature && hasCover(feature)?"has-photo":"")}>
      {feature && hasCover(feature) && <ArticleCover priority id={feature.id} version={feature.updated_at} title={feature.title} className="cover-photo"/>}
      <div className="cover-copy"><div className="cover-caption"><Pencil/>{feature ? feature.status==="draft" && !feature.extra?.platform_archive ? "继续创作" : "最近稿件" : project.name}</div>
        <h2>{feature?.title ?? (articles.isPending ? "正在载入稿件…" : "开始你的第一篇稿件")}</h2>{feature ? <Link className="btn" to={detail(feature.id)}>打开稿件<ArrowRight/></Link> : articles.isSuccess && compose}</div>
    </section><ProjectCalendar topicId={project.id}/></div>
    <ProjectAutomationSummary topicId={project.id}/>
    <ProjectSeries topicId={project.id}/>
    <section className="panel recent-panel"><div className="panel-heading"><h2>最近稿件</h2><Link className="link-button" to={"/articles"+suffix}>查看全部<ChevronRight/></Link></div>
      {rows.length ? <ManuscriptTable groups={rows.slice(0,5).map(a=>[a])}/> : <p className="empty">{articles.isPending ? "正在载入…" : "本项目暂无稿件"}</p>}</section>
  </>
}
