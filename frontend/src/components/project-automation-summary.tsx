import { Link } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"

const schedule = {unbound:"未绑定",disabled:"已停用",enabled:"已启用",unavailable:"无法读取"}
const runStatus: Record<string,string> = {
  paused:"等待作者指定", actionable:"有待处理选题", waiting_review:"等待人工确认", empty:"无符合路线的题",
  degraded:"来源部分不可用", error:"运行失败", idle:"无待处理工作", review:"已送审", draft:"已出草稿",
}

export function ProjectAutomationSummary({ topicId }: { topicId: number }) {
  const result = useQuery({queryKey:["news-automation",topicId],queryFn:()=>api.newsAutomation(topicId),refetchInterval:60_000})
  const status = result.data
  if (!status || (status.state==="unbound" && !status.poll.at && !status.run.at)) return null
  const latest = [status.poll,status.run].filter(item=>item.at)
    .sort((a,b)=>(b.at ?? "").localeCompare(a.at ?? ""))[0]
  const time = latest?.at ?? status.last
  return <section className="panel settings-section">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2>新闻自动化</h2><Link className="link-button" to={`/news?topic=${topicId}`}>查看订阅运行</Link>
    </div>
    <p className="text-sm text-muted-foreground">{schedule[status.state]}
      {status.overdue && " · 已超过预定唤醒时间"}
      {latest?.status && " · "+(runStatus[latest.status] ?? latest.status)}
      {time && " · "+new Date(time).toLocaleString("zh-CN",{hour12:false})}</p>
  </section>
}
