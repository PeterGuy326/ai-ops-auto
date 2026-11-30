import { Link, useLocation } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { QueryError } from "@/components/query-error"

const labels: Record<string,string> = {draft:"待送审", approval_pending:"待审核", approved:"待排程", scheduled:"已排程", cancelled:"已失效", rejected:"已退回",expired:"已过期"}

export default function ProjectPlans() {
  const {topicId} = useTopicFilter()
  const calendar = useLocation().pathname === "/calendar"
  const plans = useQuery({queryKey:["project-plans",topicId],queryFn:()=>api.projectPlans(topicId!),enabled:!!topicId})
  const rows = (plans.data ?? []).filter(p => !calendar || ["approval_pending","approved","scheduled"].includes(p.state))
  const local = (value:string) => new Date(value.endsWith("Z") ? value : value+"Z")
  return <section className="mx-auto max-w-4xl space-y-4"><h1 className="text-2xl font-semibold">{calendar ? "发布日历" : "发布审核"}</h1>
    <QueryError error={plans.error}/>
    {!topicId ? <p>请选择创作项目。</p> : plans.isSuccess && !rows.length && <p>本项目暂无发布计划。</p>}
    {rows.map((r,i) => <div key={r.id}>{(!i || local(rows[i-1].planned_for).toDateString()!==local(r.planned_for).toDateString()) &&
      <h2 className="my-3 font-semibold">{local(r.planned_for).toLocaleDateString("zh-CN")}</h2>}
      <Link className="flex flex-wrap items-center gap-4 rounded border p-3" to={"/articles/"+r.article_id+"?topic="+topicId+"&review="+r.id}>
        <time>{local(r.planned_for).toLocaleTimeString("zh-CN")}</time><strong>{r.title}</strong>
        <span>账号 {r.account_ids.map(id=>"#"+id).join("、")}</span><span>{labels[r.state] ?? r.state}</span></Link></div>)}
  </section>
}
