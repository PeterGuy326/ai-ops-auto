import { Link, Outlet, useLocation, useMatch } from "react-router-dom"
import { AppSidebar } from "./app-sidebar"
import {
  SidebarInset,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import { Separator } from "@/components/ui/separator"
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
} from "@/components/ui/breadcrumb"
import { TopicSwitcher } from "@/components/topics/topic-switcher"

const TITLES: Record<string, string> = {
  "/workspace": "创作工作台",
  "/news": "科技热点",
  "/line": "内容路线",
  "/team": "AI 商业本体论",
  "/dashboard": "总览",
  "/topics": "专题",
  "/articles": "文章",
  "/accounts": "账号",
  "/jobs": "发布记录",
  "/calendar": "发布日历",
  "/reviews": "发布审核",
}

export function MainLayout() {
  const { pathname, search } = useLocation()
  const articleDetail = useMatch("/articles/:id")
  const topicDetail = useMatch("/topics/:id")
  const section = "/" + (pathname.split("/")[1] ?? "")
  // 详情页面包屑回到来源列表，并带上 ?topic= 等筛选条件
  const back = `/articles${search}`

  return (
    <SidebarProvider>
      <AppSidebar />
      <SidebarInset>
        <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-2 border-b bg-background/95 px-4 backdrop-blur supports-[backdrop-filter]:bg-background/60">
          <SidebarTrigger className="-ml-1" />
          <Separator orientation="vertical" className="mr-2 h-4" />
          <Breadcrumb>
            <BreadcrumbList>
              {articleDetail ? (
                <>
                  <BreadcrumbItem>
                    <BreadcrumbLink asChild>
                      <Link to={back}>文章库</Link>
                    </BreadcrumbLink>
                  </BreadcrumbItem>
                  <BreadcrumbItem>
                    <BreadcrumbPage>稿件详情</BreadcrumbPage>
                  </BreadcrumbItem>
                </>
              ) : topicDetail ? (
                <>
                  <BreadcrumbItem>
                    <BreadcrumbLink asChild>
                      <Link to="/topics">专题</Link>
                    </BreadcrumbLink>
                  </BreadcrumbItem>
                  <BreadcrumbItem>
                    <BreadcrumbPage>专题详情</BreadcrumbPage>
                  </BreadcrumbItem>
                </>
              ) : (
                <BreadcrumbItem>
                  <BreadcrumbPage>{TITLES[section] ?? "ai-ops-auto"}</BreadcrumbPage>
                </BreadcrumbItem>
              )}
            </BreadcrumbList>
          </Breadcrumb>
          <div className="ml-auto">
            <TopicSwitcher />
          </div>
        </header>
        <main className="flex-1 p-6">
          <div key={pathname + search}><Outlet /></div>
        </main>
      </SidebarInset>
    </SidebarProvider>
  )
}
