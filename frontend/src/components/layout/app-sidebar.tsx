import { Link, useLocation, useNavigate } from "react-router-dom"
import { CalendarDays, ClipboardCheck, FileClock, Files, House, MessageSquare, Monitor, Settings, UserRound, Users, Wrench } from "lucide-react"
import { useQuery } from "@tanstack/react-query"
import { api, type Topic } from "@/lib/api"

import { Select, SelectContent, SelectItem, SelectSeparator, SelectTrigger } from "@/components/ui/select"
import { Bookmark } from "lucide-react"

const navigation = [
  { path: "/workspace", label: "工作台", icon: House },
  { path: "/accounts", label: "账号管理", icon: Users },
  { path: "/articles", label: "内容库", icon: Files },
  { path: "/references", label: "参考库", icon: Bookmark },
  { path: "/calendar", label: "发布日历", icon: CalendarDays },
  { path: "/reviews", label: "发布审核", icon: ClipboardCheck },
  { path: "/jobs", label: "发布记录", icon: FileClock },
  { path: "/profile", label: "个人画像", icon: UserRound },
  { path: "/im", label: "IM 发送", icon: MessageSquare },
  { path: "/tools", label: "运营工具", icon: Wrench },
  { path: "/settings", label: "项目设置", icon: Settings },
]

export function AppSidebar({ topics, project, close }: { topics: Topic[]; project?: Topic; close?: () => void }) {
  const { pathname, search } = useLocation()
  const navigate = useNavigate()
  const plans = useQuery({queryKey:["project-plans",project?.id],queryFn:()=>api.projectPlans(project!.id),enabled:!!project})
  const pending = plans.data?.filter(p=>p.state==="approval_pending").length ?? 0
  const active = new URLSearchParams(search).has("review") ? "/reviews" : navigation.find(n => pathname.split("/")[1] === n.path.slice(1))?.path ?? "/tools"
  function switchProject(target: string) {
    if (target === "new") {
      navigate("/settings")
    } else if (target === "all") {
      navigate(["/accounts", "/articles", "/jobs"].includes(pathname) ? pathname : "/articles")
    } else {
      const page = navigation.some(item => item.path === pathname) ? pathname : "/workspace"
      navigate(page + "?topic=" + target)
    }
    close?.()
  }

  return <>
    <Link className="wordmark" to={"/workspace" + (project ? "?topic="+project.id : "")} onClick={close}><span className="mark" aria-hidden="true"><i/><i/><i/></span>创作工作台</Link>
    <Select value={project ? String(project.id) : ""} onValueChange={switchProject}>
      <SelectTrigger className="project-picker" aria-label={"切换创作项目，" + (project?.name ?? "选择项目")}>
        <span className="monogram" aria-hidden="true">{project?.name.slice(0, 1) || "项"}</span>
        <span className="project-name">{project?.name ?? "选择项目"}</span>
      </SelectTrigger>
      <SelectContent align="start" className="project-options">
        {topics.map(topic => <SelectItem key={topic.id} value={String(topic.id)}>{topic.name}</SelectItem>)}
        {topics.length > 0 && <SelectSeparator/>}
        <SelectItem value="all">全部项目</SelectItem>
        <SelectItem value="new">＋ 创建项目</SelectItem>
      </SelectContent>
    </Select>
    <nav aria-label="主导航">{navigation.map(n=><Link key={n.path} className="nav-item" data-view={n.path.slice(1)} aria-current={active===n.path ? "page" : undefined} to={n.path+(project ? "?topic="+project.id : "")} onClick={close}><n.icon/>{n.label}{n.path==="/reviews" && pending>0 && <span className="count">{pending}</span>}</Link>)}</nav>
    <div className="local-status"><Monitor/><div>创作工作区<small>{project?.name ?? "项目管理"}</small></div></div>
  </>
}
