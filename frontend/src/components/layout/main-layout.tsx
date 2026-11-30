import { useEffect, useState } from "react"
import { Link, Outlet, useLocation } from "react-router-dom"
import { Menu, Search } from "lucide-react"
import { useQuery } from "@tanstack/react-query"
import { AppSidebar } from "./app-sidebar"
import { articleStatus, platformNames } from "@/lib/article-labels"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet"
import { Input } from "@/components/ui/input"
import { QueryError } from "@/components/query-error"

const names: Record<string,string> = {accounts:"账号管理", articles:"内容库", calendar:"发布日历", reviews:"发布审核", jobs:"发布记录", settings:"项目设置", tools:"运营工具"}
export function MainLayout() {
  const { pathname, search } = useLocation()
  const { topicId } = useTopicFilter()
  const topics = useQuery({ queryKey:["topics"], queryFn:api.topics })
  const project = topics.data?.find(t=>t.id===topicId)
  const [drawer, setDrawer] = useState(false)
  const [open, setOpen] = useState(false)
  const [term, setTerm] = useState("")
  const articles = useQuery({queryKey:["articles",{topic_id:topicId}],queryFn:()=>api.articles(topicId),enabled:open})
  useEffect(()=>{
    function shortcut(e:KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase()==="k") {e.preventDefault();setOpen(v=>!v)}
    }
    window.addEventListener("keydown",shortcut)
    return ()=>window.removeEventListener("keydown",shortcut)
  },[])
  const results = (articles.data ?? []).filter(a=>a.title.toLowerCase().includes(term.trim().toLowerCase()))
  const page = pathname.startsWith("/articles/") ? new URLSearchParams(search).has("review") ? "发布审核" : "稿件详情" : names[pathname.slice(1)]
  return <div className="studio shell"><aside className="sidebar"><AppSidebar topics={topics.data ?? []} project={project}/></aside>
    <div className="workspace"><header className="topbar"><div className="crumb">
      <Sheet open={drawer} onOpenChange={setDrawer}><SheetTrigger asChild><button id="mobile-menu" className="icon-button" aria-label="打开导航"><Menu/></button></SheetTrigger>
        <SheetContent aria-describedby={undefined} side="left" className="studio mobile-drawer"><SheetTitle className="sr-only">项目导航</SheetTitle><AppSidebar topics={topics.data ?? []} project={project} close={()=>setDrawer(false)}/></SheetContent></Sheet>
      <span className="crumb-root">创作项目</span><span className="slash">/</span><strong id="crumb-project">{project?.name ?? "全部项目"}</strong>
      {page && <span id="crumb-page"> / {page}</span>}</div>
      <Dialog open={open} onOpenChange={next=>{setOpen(next);if(!next)setTerm("")}}><DialogTrigger asChild><button className="search-open" aria-label="搜索稿件"><Search/><span>搜索稿件</span><kbd>Ctrl K</kbd></button></DialogTrigger>
        <DialogContent className="studio-dialog" aria-describedby={undefined}><DialogTitle>搜索稿件</DialogTitle><Input autoFocus aria-label="稿件标题关键词" placeholder="输入稿件标题" value={term} onChange={e=>setTerm(e.target.value)}/>
          <QueryError error={articles.error}/><div className="max-h-80 overflow-auto">{articles.isPending ? "正在载入…" : results.length ? results.map(a=><Link key={a.id} className="result" to={"/articles/"+a.id+"?topic="+a.topic_id} onClick={()=>{setOpen(false);setTerm("")}}><span>{a.title}<small>{a.target_platforms.map(k=>platformNames[k] ?? k).join("、") || "母稿"} · {articleStatus(a)}</small></span></Link>) : "没有匹配的稿件"}</div>
        </DialogContent></Dialog>
    </header><main className="studio-main"><div key={pathname+search}><Outlet/></div></main></div></div>
}
