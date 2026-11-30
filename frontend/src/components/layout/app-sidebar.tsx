import { Link, useLocation } from "react-router-dom";
import {
  LayoutDashboard,
  Radio,
  BookOpen,
  FileText,
  Users,
  ListChecks,
  Rocket,
  Compass,
} from "lucide-react";
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";

const NAV = [
  { title: "创作工作台", url: "/workspace", icon: FileText },
  { title: "总览", url: "/dashboard", icon: LayoutDashboard },
  // 专题作为一等公民：置顶在"账号"/"文章"之前
  { title: "科技热点", url: "/news", icon: Radio },
  { title: "内容路线", url: "/line", icon: Compass },
  { title: "AI 商业本体论", url: "/team", icon: BookOpen },
  { title: "专题", url: "/topics", icon: BookOpen },
  { title: "账号管理", url: "/accounts", icon: Users },
  { title: "文章", url: "/articles", icon: FileText },
  { title: "发布审核", url: "/reviews", icon: ListChecks },
  { title: "发布日历", url: "/calendar", icon: BookOpen },
  { title: "发布记录", url: "/jobs", icon: ListChecks },
];

export function AppSidebar() {
  const { pathname, search } = useLocation();
  const topic = new URLSearchParams(search).get("topic");

  return (
    <Sidebar collapsible="icon">
      <SidebarHeader>
        <div className="flex items-center gap-2 px-2 py-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
            <Rocket className="size-4" />
          </div>
          <div className="flex flex-col text-sm leading-tight">
            <span className="font-semibold">ai-ops-auto</span>
            <span className="text-xs text-muted-foreground">运营自动化</span>
          </div>
        </div>
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupLabel>管理</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              {NAV.map((item) => {
                const isActive =
                  pathname === item.url ||
                  (item.url !== "/" && pathname.startsWith(item.url + "/"));
                return (
                  <SidebarMenuItem key={item.url}>
                    <SidebarMenuButton asChild isActive={isActive}>
                      <Link to={item.url + (topic ? "?topic=" + topic : "")}>
                        <item.icon />
                        <span>{item.title}</span>
                      </Link>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                );
              })}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
    </Sidebar>
  );
}
