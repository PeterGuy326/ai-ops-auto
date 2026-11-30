import { useState } from "react"
import { Link } from "react-router-dom"
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { Input } from "@/components/ui/input"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"

export default function ProjectSettings() {
  const {topicId, setTopicId} = useTopicFilter()
  const topics = useQuery({queryKey: ["topics"], queryFn: api.topics})
  const project = topics.data?.find(t => t.id === topicId)
  const [projectName, setProjectName] = useState<string | null>(null)
  const [name, setName] = useState("")
  const client = useQueryClient()
  const rename = useMutation({mutationFn: () => api.updateTopic(topicId!,{name:projectName!.trim()}),
    onSuccess: async () => {await client.invalidateQueries({queryKey:["topics"]}); setProjectName(null)}})
  const create = useMutation({
    mutationFn: () => api.createTopic({name: name.trim() || "我的创作", category: "general", keywords: [], target_platforms: []}),
    onSuccess: async t => { await client.invalidateQueries({queryKey: ["topics"]}); setTopicId(t.id) },
  })
  const unassigned = useQuery({queryKey: ["unassigned"], queryFn: api.unassigned, enabled: !!project})
  const claim = useMutation({mutationFn: ({kind,id}: {kind: string; id: number|string}) => api.claim(topicId!, kind, id),
    onSuccess: () => client.invalidateQueries()})
  return <section><div className="page-heading"><div><h1>项目设置</h1><p className="subtitle">{project?.name ?? "创作项目"}</p></div></div><div className="panel inspector space-y-4">
    {project ? <><h2>项目名称与旧数据认领</h2>
        <form className="my-3 flex max-w-md items-center gap-2" onSubmit={e=>{e.preventDefault(); rename.mutate()}}>
          <Input aria-label="项目名称" maxLength={128} value={projectName ?? project.name} onChange={e=>setProjectName(e.target.value)}/>
          <Button disabled={!projectName?.trim() || projectName.trim()===project.name || rename.isPending}>保存名称</Button></form>
        <Link className="underline" to={"/topics/"+project.id+"?topic="+project.id}>查看项目详情</Link>
        {Object.entries(unassigned.data ?? {}).flatMap(([kind,rows]) => rows.map(row => <p key={kind+row.id}>
          {kind === "voices" ? "文风" : "账号"} · {row.name} · #{String(row.id).slice(0,8)} <Button variant="outline" disabled={claim.isPending} onClick={() => claim.mutate({kind,id:row.id})}>认领至{project.name}</Button></p>))}
      </> : <div className="flex flex-wrap gap-3">{topics.data?.map(t =>
        <Button key={t.id} variant="outline" onClick={() => setTopicId(t.id)}>{t.name}</Button>)}</div>}
    <form className="flex max-w-md gap-2" onSubmit={e => {e.preventDefault(); create.mutate()}}>
      <Input aria-label="新项目名称" placeholder="新项目名称，默认「我的创作」" value={name} maxLength={128} onChange={e => setName(e.target.value)}/>
      <Button disabled={create.isPending}>创建项目</Button></form>
    <QueryError error={topics.error || rename.error || create.error || claim.error || unassigned.error}/>
  </div></section>
}
