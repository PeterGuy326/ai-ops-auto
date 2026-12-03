import { lazy, Suspense, type ComponentType } from "react";
import { Route, Routes, Navigate } from "react-router-dom";
import { MainLayout } from "@/components/layout/main-layout";
import { Skeleton } from "@/components/ui/skeleton";

// 页面按路由懒加载：首页带 recharts、详情页带 react-markdown，列表页都不需要。
const pages = {
  settings: lazy(() => import("@/pages/project-settings")),
  profile: lazy(() => import("@/pages/profile")),
  imSend: lazy(() => import("@/pages/im-send")),
  tools: lazy(() => import("@/pages/tools")),
  plans: lazy(() => import("@/pages/project-plans")),
  workspace: lazy(() => import("@/pages/workspace")),
  dashboard: lazy(() => import("@/pages/dashboard")),
  news: lazy(() => import("@/pages/news")),
  team: lazy(() => import("@/pages/news-team")),
  topics: lazy(() => import("@/pages/topics")),
  topicDetail: lazy(() => import("@/pages/topic-detail")),
  articles: lazy(() => import("@/pages/articles")),
  references: lazy(() => import("@/pages/references")),
  articleDetail: lazy(() => import("@/pages/article-detail")),
  editorialLine: lazy(() => import("@/pages/editorial-line")),
  accounts: lazy(() => import("@/pages/accounts")),
  jobs: lazy(() => import("@/pages/jobs")),
} satisfies Record<string, ComponentType>;

function RouteFallback() {
  return (
    <div className="mx-auto w-full max-w-6xl space-y-6" role="status" aria-label="正在载入页面">
      <Skeleton className="h-5 w-32" />
      <Skeleton className="h-10 w-3/4" />
      <Skeleton className="h-96" />
    </div>
  );
}

function Lazy({ page: Page }: { page: ComponentType }) {
  return (
    <Suspense fallback={<RouteFallback />}>
      <Page />
    </Suspense>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<MainLayout />}>
        <Route index element={<Navigate to="/workspace" replace />} />
        <Route path="settings" element={<Lazy page={pages.settings} />} />
        <Route path="profile" element={<Lazy page={pages.profile} />} />
        <Route path="im" element={<Lazy page={pages.imSend} />} />
        <Route path="tools" element={<Lazy page={pages.tools} />} />
        <Route path="reviews" element={<Lazy page={pages.plans} />} />
        <Route path="calendar" element={<Lazy page={pages.plans} />} />
        <Route path="workspace" element={<Lazy page={pages.workspace} />} />
        <Route path="news" element={<Lazy page={pages.news} />} />
        <Route path="team" element={<Lazy page={pages.team} />} />
        <Route path="dashboard" element={<Lazy page={pages.dashboard} />} />
        <Route path="topics" element={<Lazy page={pages.topics} />} />
        <Route path="topics/:id" element={<Lazy page={pages.topicDetail} />} />
        <Route path="articles/:id" element={<Lazy page={pages.articleDetail} />} />
        <Route path="line" element={<Lazy page={pages.editorialLine} />} />
        <Route path="articles" element={<Lazy page={pages.articles} />} />
        <Route path="references" element={<Lazy page={pages.references} />} />
        <Route path="accounts" element={<Lazy page={pages.accounts} />} />
        <Route path="jobs" element={<Lazy page={pages.jobs} />} />
      </Route>
    </Routes>
  );
}
