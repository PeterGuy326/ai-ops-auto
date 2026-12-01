import { Link } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { request } from "@/lib/api"
import { localTime } from "@/lib/publication-labels"
import { QueryError } from "@/components/query-error"

type Task = { id: number; title: string; planned_for?: string }
type Queue = { manuscripts: Task[]; approvals: Task[]; receipts: Task[] }

function TaskGroup({title, rows, href}: {title: string; rows: Task[]; href: (id: number) => string}) {
  const link = (task: Task) => <li key={task.id}><Link to={href(task.id)}>
    <span>{task.title}</span>{task.planned_for && <small>{localTime(task.planned_for).toLocaleString("zh-CN")}</small>}
  </Link></li>
  return <section className="workspace-task-group" aria-label={title}>
    <h3>{title} <span>{rows.length}</span></h3>
    {rows.length ? <ul>{rows.slice(0,3).map(link)}</ul> : <p>暂无</p>}
    {rows.length > 3 && <details><summary>查看其余 {rows.length-3} 项</summary><ul>{rows.slice(3).map(link)}</ul></details>}
  </section>
}

export function WorkspaceTasks({topicId}: {topicId: number}) {
  const queue = useQuery({queryKey:["work-queue",topicId], staleTime:0,
    queryFn:()=>request<Queue>(`/topics/${topicId}/work-queue`)})
  return <section className="panel workspace-tasks" aria-label="项目待办">
    <div className="panel-heading"><h2>项目待办</h2></div>
    <QueryError error={queue.error}/>
    {queue.isPending && <p role="status">正在读取待办…</p>}
    {queue.data && <div className="workspace-task-groups">
      <TaskGroup title="待定稿" rows={queue.data.manuscripts} href={id=>`/articles/${id}?topic=${topicId}`}/>
      <TaskGroup title="待我审核" rows={queue.data.approvals} href={id=>`/reviews?topic=${topicId}&review=${id}`}/>
      <TaskGroup title="待人工核对" rows={queue.data.receipts} href={id=>`/jobs?topic=${topicId}&job=${id}`}/>
    </div>}
  </section>
}
