import { ArrowUpRight, FolderPlus, Inbox, Settings2 } from "lucide-react"
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { useState } from "react"
import { Link } from "react-router-dom"
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { Input } from "@/components/ui/input"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"
import { AgentConnections } from "@/components/agent-connections"
import { CreateProjectForm, LocalAgentPanel, ProjectWritingPanel } from "@/components/project-writing-settings"

export default function ProjectSettings() {
  const {topicId, setTopicId} = useTopicFilter()
  return <SettingsForProject key={topicId ?? "empty"} topicId={topicId} setTopicId={setTopicId}/>
}

function SettingsForProject({topicId, setTopicId}: ReturnType<typeof useTopicFilter>) {
  const topics = useQuery({queryKey: ["topics"], queryFn: api.topics})
  const project = topics.data?.find(t => t.id === topicId)
  const [projectName, setProjectName] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const client = useQueryClient()
  function openProject(id: number) { setCreating(false); setTopicId(id) }
  const rename = useMutation({mutationFn: () => api.updateTopic(topicId!,{name:projectName!.trim()}),
    onSuccess: async () => {await client.invalidateQueries({queryKey:["topics"]}); setProjectName(null)}})
  const unassigned = useQuery({queryKey: ["unassigned"], queryFn: api.unassigned, enabled: !!project})
  const claim = useMutation({mutationFn: ({kind,id}: {kind: string; id: number|string}) => api.claim(topicId!, kind, id),
    onSuccess: () => client.invalidateQueries()})
  const legacyRows = Object.entries(unassigned.data ?? {}).flatMap(([kind, rows]) =>
    rows.map(row => ({ ...row, kind })))

  return <section>
    <header className="page-heading">
      <div><h1>项目设置</h1><p className="subtitle">{project?.name ?? "创作项目"}</p></div>
      {project && <Dialog open={creating} onOpenChange={setCreating}>
        <DialogTrigger asChild><Button variant="outline"><FolderPlus/>创建项目</Button></DialogTrigger>
        <DialogContent className="studio-dialog" aria-describedby={undefined}><DialogTitle>创建项目</DialogTitle><CreateProjectForm onCreated={openProject}/></DialogContent>
      </Dialog>}
    </header>
    <QueryError error={topics.error}/>
    {project ? <div className="settings-grid">
      <section className="panel settings-section">
        <header><Settings2 aria-hidden="true"/><h2>基本信息</h2></header>
        <form className="settings-form" onSubmit={e => { e.preventDefault(); rename.mutate() }}>
          <Label htmlFor="project-name-input">项目名称</Label>
          <Input id="project-name-input" maxLength={128} value={projectName ?? project.name} onChange={e => setProjectName(e.target.value)}/>
          <Button disabled={!projectName?.trim() || projectName.trim()===project.name || rename.isPending}>保存名称</Button>
          <QueryError error={rename.error}/>
        </form>
        <Link className="settings-details" to={"/topics/"+project.id+"?topic="+project.id}>查看项目详情<ArrowUpRight size={15}/></Link>
        <Link className="settings-details" to={`/news?topic=${project.id}&section=team`}>配置项目协作与 GitHub<ArrowUpRight size={15}/></Link>
      </section>
      <ProjectWritingPanel key={"writing:"+project.id} topicId={project.id}/>
      <LocalAgentPanel topicId={project.id}/>
      <AgentConnections key={"agent:"+project.id} topicId={project.id}/>
      <section className="panel settings-section">
        <header><Inbox aria-hidden="true"/><h2>旧数据认领</h2></header>
        <QueryError error={unassigned.error || claim.error}/>
        {unassigned.isPending && <p className="settings-note">正在读取旧数据…</p>}
        {unassigned.isSuccess && !legacyRows.length && <p className="settings-note">暂无待认领的账号或文风档案。</p>}
        {legacyRows.map(row => <div className="claim-row" key={row.kind+row.id}>
          <div><strong>{row.name}</strong><small>{row.kind==="voices" ? "文风" : "账号"} · #{String(row.id).slice(0,8)}</small></div>
          <Button variant="outline" size="sm" disabled={claim.isPending} onClick={()=>claim.mutate({kind:row.kind,id:row.id})}>认领至{project.name}</Button>
        </div>)}
      </section>
    </div> : <div className="settings-grid">
      <section className="panel settings-section"><header><FolderPlus/><h2>创建项目</h2></header><CreateProjectForm onCreated={openProject}/></section>
      {!!topics.data?.length && <section className="panel settings-section"><header><Settings2/><h2>已有项目</h2></header>
        {topics.data.map(t => <button className="result" key={t.id} onClick={()=>setTopicId(t.id)}>{t.name}<ArrowUpRight size={15}/></button>)}
      </section>}
    </div>}
  </section>
}
