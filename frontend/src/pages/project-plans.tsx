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
  const plan = params.has("review") ? rows.find(p=>String(p.id)===params.get("review")) : rows.find(p=>p.state==="approval_pending") ?? rows.at(-1)
  const article = useQuery({queryKey:["article",plan?.article_id],queryFn:()=>api.article(plan!.article_id),enabled:!!plan && !calendar})
  return <><div className="page-heading"><div><h1>{calendar?"发布日历":"发布审核"}</h1><p className="subtitle">{topics.data?.find(t=>t.id===topicId)?.name ?? "请选择创作项目"}</p></div>
    {!calendar && rows.length>0 && <select className="select-control" aria-label="选择审核计划" value={plan?.id ?? ""} onChange={e=>{const next=new URLSearchParams(params);next.set("review",e.target.value);setParams(next)}}>
      {!plan && <option disabled value="">选择计划</option>}{rows.map(p=><option key={p.id} value={p.id}>#{p.id} · {p.title} · {planLabels[p.state] ?? p.state}</option>)}</select>}</div>
    <QueryError error={plans.error || article.error}/>{topicId && (calendar ? <><ProjectCalendar topicId={topicId} full/>
      <section className="panel recent-panel"><div className="panel-heading"><h2>项目排期</h2></div><div className="record-list">{rows.filter(p=>["approval_pending","approved","scheduled"].includes(p.state)).map(p=><Link className="result" key={p.id} to={"/reviews?topic="+topicId+"&review="+p.id}><div><strong>{p.title}</strong><small>{localTime(p.planned_for).toLocaleString("zh-CN")}</small></div><span className="status">{planLabels[p.state]}</span></Link>)}</div></section></> :
      plan && article.data ? <EditionApproval key={plan.id} plan={plan} article={article.data}/> : <div className="panel empty">{plans.isPending || plan && article.isPending ? "正在载入…" : rows.length ? "当前项目没有这个计划。" : "本项目暂无发布计划。可以从平台稿选择目标账号并送审。"}</div>)}</>
}
