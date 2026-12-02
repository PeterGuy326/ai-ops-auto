import { useState } from "react"
import { Link } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  ArchiveRestore, ArrowUpRight, BookOpen, Cable, Check, ChevronRight, Feather,
  FileText, Folder, FolderOpen, GitFork, Inbox, Layers, Plus, UsersRound,
} from "lucide-react"
import { AgentConnections } from "@/components/agent-connections"
import { CreateProjectForm, LocalAgentPanel, ProjectWritingPanel } from "@/components/project-writing-settings"
import { QueryError } from "@/components/query-error"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { api, type Topic } from "@/lib/api"
import { platformNames } from "@/lib/article-labels"
import { categoryLabel } from "@/lib/topic-utils"
import projectCover from "@/assets/project-stationery.webp"
import "./project-settings.css"

const sections = [
  { value: "project", label: "项目资料", icon: FolderOpen },
  { value: "writing", label: "写作设置", icon: Feather },
  { value: "agents", label: "Agent 连接", icon: Cable },
  { value: "data", label: "数据认领", icon: ArchiveRestore },
]

function ProjectSummary({ project }: { project: Topic }) {
  const platforms = (project.target_platforms ?? []).map(key => platformNames[key] ?? key)
  return (
    <aside className="project-summary" aria-label="当前项目概览">
      <img className="project-cover" src={projectCover} alt="" width="760" height="344"/>
      <div className="project-summary-body">
        <div className="summary-identity">
          <p>当前项目</p>
          <h2 title={project.name}>{project.name}</h2>
        </div>
        <dl className="summary-stats">
          <div><dt><FileText aria-hidden="true"/>项目稿件</dt><dd>{project.article_count ?? "—"}</dd></div>
          <div><dt><UsersRound aria-hidden="true"/>关联账号</dt><dd>{project.account_count ?? "—"}</dd></div>
        </dl>
        <dl className="summary-facts">
          <div><dt>项目分类</dt><dd>{project.category === "general" ? "通用" : categoryLabel(project.category)}</dd></div>
          <div><dt>发布平台</dt><dd>{platforms.length ? platforms.join("、") : "尚未设置"}</dd></div>
          {project.created_at && <div><dt>创建日期</dt><dd><time dateTime={project.created_at}>{project.created_at.slice(0, 10)}</time></dd></div>}
        </dl>
      </div>
    </aside>
  )
}

function ProjectProfile({ project }: { project: Topic }) {
  const [name, setName] = useState<string | null>(null)
  const cache = useQueryClient()
  const rename = useMutation({
    mutationFn: (value: string) => api.updateTopic(project.id, { name: value }),
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey: ["topics"] })
      setName(null)
    },
  })
  const value = name ?? project.name
  const dirty = value.trim() !== project.name
  const canSave = dirty && !!value.trim() && !rename.isPending

  return <div className="settings-stack">
    <section className="panel settings-section">
      <header><Folder aria-hidden="true"/><h2>基本信息</h2></header>
      <form className="settings-form" onSubmit={event => {
        event.preventDefault()
        if (canSave) rename.mutate(value.trim())
      }}>
        <div className="settings-field">
          <Label htmlFor="project-name-input">项目名称</Label>
          <Input id="project-name-input" maxLength={128} value={value} disabled={rename.isPending}
            aria-describedby="project-name-hint"
            onChange={event => { setName(event.target.value); rename.reset() }}/>
          <p id="project-name-hint" className="field-hint">这个名称会显示在侧边栏的项目切换器中。</p>
        </div>
        <QueryError error={rename.error}/>
        <div className="settings-actions">
          <span className="save-state" role="status">{dirty ? "有未保存的更改" : rename.isSuccess && <><Check/>项目名称已保存</>}</span>
          <Button disabled={!canSave}>{rename.isPending ? "正在保存…" : "保存名称"}</Button>
        </div>
      </form>
    </section>
    <section className="panel settings-section project-links">
      <header><Layers aria-hidden="true"/><h2>关联设置</h2></header>
      <Link to={`/topics/${project.id}?topic=${project.id}`}>
        <span className="entry-icon"><BookOpen/></span>
        <span><strong>项目详情</strong><small>查看项目账号、稿件和发布记录</small></span>
        <ChevronRight/>
      </Link>
      <Link to={`/news?topic=${project.id}&section=team`}>
        <span className="entry-icon"><GitFork/></span>
        <span><strong>项目协作与 GitHub</strong><small>配置项目的协作与仓库连接</small></span>
        <ChevronRight/>
      </Link>
    </section>
  </div>
}

function LegacyClaims({ project }: { project: Topic }) {
  const cache = useQueryClient()
  const unassigned = useQuery({ queryKey: ["unassigned"], queryFn: api.unassigned })
  const claim = useMutation({
    mutationFn: ({ kind, id }: { kind: string; id: number | string }) => api.claim(project.id, kind, id),
    onSuccess: () => cache.invalidateQueries(),
  })
  const rows = Object.entries(unassigned.data ?? {}).flatMap(([kind, items]) => items.map(row => ({ ...row, kind })))
  return <section className="panel settings-section">
    <header><ArchiveRestore aria-hidden="true"/><h2>旧数据认领</h2></header>
    <QueryError error={unassigned.error || claim.error}/>
    {unassigned.isPending && <p role="status" className="settings-note">正在读取旧数据…</p>}
    {unassigned.isSuccess && !rows.length && <div className="settings-empty">
      <Inbox aria-hidden="true"/><p>暂无待认领的账号或文风档案</p>
    </div>}
    {rows.map(row => <div className="claim-row" key={row.kind + row.id}>
      <div><strong>{row.name}</strong><small>{row.kind === "voices" ? "文风" : "账号"} · #{String(row.id).slice(0, 8)}</small></div>
      <Button variant="outline" className="claim-target" title={`认领至${project.name}`}
        disabled={claim.isPending} onClick={() => claim.mutate(row)}><span>认领至{project.name}</span></Button>
    </div>)}
  </section>
}

function ProjectSections({ project }: { project: Topic }) {
  // Keep visited forms and one-time connection credentials available when switching tabs.
  const [visited, setVisited] = useState<string[]>(["project"])
  return <Tabs defaultValue="project" className="project-sections"
    onValueChange={next => setVisited(previous => previous.includes(next) ? previous : [...previous, next])}>
    <TabsList className="settings-tab-list" aria-label="项目设置分类">
      {sections.map(({ value, label, icon: Icon }) => <TabsTrigger className="settings-tab" key={value} value={value}>
        <Icon aria-hidden="true"/>{label}
      </TabsTrigger>)}
    </TabsList>
    <div className="settings-layout">
      <div className="settings-content">
        <TabsContent value="project" forceMount><ProjectProfile project={project}/></TabsContent>
        <TabsContent value="writing" forceMount>{visited.includes("writing") && <ProjectWritingPanel topicId={project.id}/>}</TabsContent>
        <TabsContent value="agents" forceMount>{visited.includes("agents") && <div className="settings-stack">
          <AgentConnections topicId={project.id} projectName={project.name}/><LocalAgentPanel topicId={project.id}/>
        </div>}</TabsContent>
        <TabsContent value="data"><LegacyClaims project={project}/></TabsContent>
      </div>
      <ProjectSummary project={project}/>
    </div>
  </Tabs>
}

export default function ProjectSettings() {
  const { topicId, setTopicId } = useTopicFilter()
  const topics = useQuery({ queryKey: ["topics"], queryFn: api.topics })
  const project = topics.data?.find(topic => topic.id === topicId)
  const [creating, setCreating] = useState(false)
  function openProject(id: number) { setCreating(false); setTopicId(id) }

  return <section className="project-settings">
    <header className="page-heading settings-page-heading">
      <h1>项目设置</h1>
      {project && <Dialog open={creating} onOpenChange={setCreating}>
        <DialogTrigger asChild><Button variant="outline" className="new-project-button"><Plus/>创建项目</Button></DialogTrigger>
        <DialogContent className="studio-dialog project-settings-dialog" aria-describedby={undefined}>
          <DialogTitle>创建项目</DialogTitle><CreateProjectForm onCreated={openProject}/>
        </DialogContent>
      </Dialog>}
    </header>
    <QueryError error={topics.error}/>
    {topics.isPending && <p className="settings-note" role="status">正在载入项目…</p>}
    {project ? <ProjectSections key={project.id} project={project}/> : topics.isSuccess && <div className="settings-layout settings-welcome">
      <section className="panel settings-section"><header><FolderOpen/><h2>创建项目</h2></header><CreateProjectForm onCreated={openProject}/></section>
      {!!topics.data.length && <section className="panel settings-section"><header><Layers/><h2>已有项目</h2></header>
        {topics.data.map(topic => <button className="result" key={topic.id} onClick={() => setTopicId(topic.id)}>{topic.name}<ArrowUpRight size={16}/></button>)}
      </section>}
    </div>}
  </section>
}
