import { useState } from "react"
import { Link } from "react-router-dom"
import { ChevronLeft, ChevronRight } from "lucide-react"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { QueryError } from "@/components/query-error"

import { localTime, planLabels } from "@/lib/publication-labels"

function offset(date:Date, days:number) {
  const result = new Date(date)
  result.setDate(result.getDate()+days)
  return result
}
export function ProjectCalendar({topicId, full=false}:{topicId:number;full?:boolean}) {
  const plans = useQuery({queryKey:["project-plans",topicId],queryFn:()=>api.projectPlans(topicId)})
  const [day,setDay] = useState(()=>new Date())
  const monday = offset(day,-((day.getDay()+6)%7))
  const week = Array.from({length:7},(_,i)=>offset(monday,i))
  const rows = (plans.data ?? []).filter(p=>["approval_pending","approved","scheduled"].includes(p.state))
  const sameDay = (s:string,d:Date)=>localTime(s).toDateString()===d.toDateString()
  const events = rows.filter(p=>sameDay(p.planned_for,day)).sort((a,b)=>localTime(a.planned_for).getTime()-localTime(b.planned_for).getTime())
  return <section className={"panel calendar-card "+(full ? "full-calendar" : "")}>
    <div className="panel-heading"><h2>{full?"本周排期":"发布日历"}</h2><div className="calendar-controls">
      <button className="icon-button" aria-label="上一周" onClick={()=>setDay(offset(day,-7))}><ChevronLeft/></button>
      <span>{day.toLocaleDateString("zh-CN",{year:"numeric",month:"long"})}</span>
      <button className="icon-button" aria-label="下一周" onClick={()=>setDay(offset(day,7))}><ChevronRight/></button>
    </div></div><div className="week-strip">{week.map((d,i)=><button className={"day "+(rows.some(p=>sameDay(p.planned_for,d))?"has-event":"")} key={d.toDateString()}
      aria-label={d.toLocaleDateString("zh-CN")} aria-pressed={d.toDateString()===day.toDateString()} onClick={()=>setDay(d)}><small>{"一二三四五六日"[i]}</small><b>{d.getDate()}</b></button>)}</div>
    <div className="agenda"><QueryError error={plans.error}/>{events.map(p=><Link key={p.id} className="event" to={"/reviews?topic="+topicId+"&review="+p.id}>
      <time>{localTime(p.planned_for).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit"})}</time><span className="event-body"><small>账号 {p.account_ids.map(id=>"#"+id).join("、")}</small><strong>{p.title}</strong></span>
      <span className={"status "+(p.state==="approval_pending"?"pending":"scheduled")}>{planLabels[p.state]}</span></Link>)}
      {plans.isSuccess && !events.length && <p className="empty">当天暂无发布计划</p>}</div>
  </section>
}
