import { CalendarDays, ClipboardCheck } from "lucide-react"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { Link, useLocation, useSearchParams } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { QueryError } from "@/components/query-error"
import { ProjectCalendar } from "@/components/project-calendar"
import { localTime, planLabels } from "@/lib/publication-labels"
import { EditionApproval } from "@/components/edition-approval"

export default function ProjectPlans() {
  const {topicId} = useTopicFilter()
  const calendar = useLocation().pathname==="/calendar"
  const [params,setParams] = useSearchParams()
  const topics = useQuery({queryKey:["topics"],queryFn:api.topics})
  const plans = useQuery({queryKey:["project-plans",topicId],queryFn:()=>api.projectPlans(topicId!),enabled:!!topicId})
  const rows = plans.data ?? []
  const scheduled = rows.filter(p=>["approval_pending","approved","scheduled"].includes(p.state))
  const plan = params.has("review") ? rows.find(p=>String(p.id)===params.get("review")) : rows.find(p=>p.state==="approval_pending") ?? rows.at(-1)
  const article = useQuery({queryKey:["article",plan?.article_id],queryFn:()=>api.article(plan!.article_id),enabled:!!plan && !calendar})
  return <><div className="page-heading"><div><h1>{calendar?"发布日历":"发布审核"}</h1><p className="subtitle">{topics.data?.find(t=>t.id===topicId)?.name ?? "请选择创作项目"}</p></div>
    {!calendar && rows.length>0 && <FieldSelect compact label="选择审核计划" placeholder="选择计划" value={String(plan?.id ?? "")} onValueChange={value => {
      const next = new URLSearchParams(params)
      next.set("review", value)
      setParams(next)
    }}>
      {rows.map(p=><SelectItem key={p.id} value={String(p.id)}>#{p.id} · {p.title} · {planLabels[p.state] ?? p.state}</SelectItem>)}</FieldSelect>}</div>
    <QueryError error={plans.error || article.error}/>{!topicId && <div className="panel menu-empty"><CalendarDays/><h2>选择要查看的项目</h2><Link className="link-button" to="/settings">选择项目</Link></div>}{topicId && (calendar ? <><ProjectCalendar topicId={topicId} full/>
      <section className="panel recent-panel"><div className="panel-heading"><h2>项目排期</h2></div><div className="record-list">{scheduled.map(p=><Link className="result" key={p.id} to={"/reviews?topic="+topicId+"&review="+p.id}><div><strong>{p.title}</strong><small>{localTime(p.planned_for).toLocaleString("zh-CN")}</small></div><span className="status">{planLabels[p.state]}</span></Link>)}</div>{plans.isSuccess && !scheduled.length && <p className="empty">本项目暂无待审核或已安排的排期。</p>}</section></> :
      plan && article.data ? <EditionApproval key={plan.id} plan={plan} article={article.data}/> : plans.isError || article.isError ? null : <div className="panel menu-empty">
        <ClipboardCheck aria-hidden="true"/>
        <h2>{plans.isPending || plan && article.isPending ? "正在载入…" : rows.length ? "未找到这个计划" : "暂无发布计划"}</h2>
        {plans.isSuccess && !rows.length && <><p>在平台稿中选好账号与时间，送审后可在这里核对。</p>
          <Link className="link-button" to={"/articles?topic="+topicId}>前往内容库</Link></>}
      </div>)}</>
}
