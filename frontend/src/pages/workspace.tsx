import { useState } from "react"
import { Link } from "react-router-dom"
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { WritingLibrary } from "@/components/writing-library"
import { Input } from "@/components/ui/input"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"

export default function Workspace() {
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
  const articles = useQuery({queryKey: ["articles", {topic_id: topicId}], queryFn: () => api.articles(topicId), enabled: !!project})
  const unassigned = useQuery({queryKey: ["unassigned"], queryFn: api.unassigned, enabled: !!project})
  const jobs = useQuery({queryKey:["jobs",{topic_id:topicId}],queryFn:()=>api.jobs(topicId),enabled:!!project})
  const claim = useMutation({mutationFn: ({kind,id}: {kind: string; id: number|string}) => api.claim(topicId!, kind, id),
    onSuccess: () => client.invalidateQueries()})
  return <section className="mx-auto max-w-5xl space-y-5">
    <h1 className="text-2xl font-semibold">{project?.name ?? "创作工作台"}</h1>
    {project ? <>
      <WritingLibrary topicId={project.id} topics={[project]} articles={articles.data ?? []}/>
      <nav className="flex flex-wrap gap-5 underline">{[["内容库","articles"],["账号管理","accounts"],["发布审核","reviews"],["发布日历","calendar"],["发布记录","jobs"]].map(([label,path]) =>
        <Link key={path} to={"/"+path+"?topic="+project.id}>{label}</Link>)}</nav>
      {jobs.data?.filter(j=>j.needs_review).map(j=><Link key={j.id} className="block underline" to={"/jobs?topic="+project.id+"&job="+j.id}>待人工核对 · {j.title} · 任务 #{j.id}</Link>)}
      <h2 className="font-semibold">最近稿件</h2>
      {articles.data?.slice(0,8).map(a => <p key={a.id}><Link className="underline" to={"/articles/"+a.id+"?topic="+project.id}>{a.title}</Link></p>)}
      {articles.data?.length === 0 && <p>这个项目还没有稿件。</p>}
      <details><summary>项目设置与旧数据认领</summary>
        <form className="my-3 flex max-w-md items-center gap-2" onSubmit={e=>{e.preventDefault(); rename.mutate()}}>
          <Input aria-label="项目名称" maxLength={128} value={projectName ?? project.name} onChange={e=>setProjectName(e.target.value)}/>
          <Button disabled={!projectName?.trim() || projectName.trim()===project.name || rename.isPending}>保存名称</Button></form>
        <Link className="underline" to={"/topics/"+project.id+"?topic="+project.id}>查看项目详情</Link>
        {Object.entries(unassigned.data ?? {}).flatMap(([kind,rows]) => rows.map(row => <p key={kind+row.id}>
          {kind === "voices" ? "文风" : "账号"} · {row.name} · #{String(row.id).slice(0,8)} <Button variant="outline" disabled={claim.isPending} onClick={() => claim.mutate({kind,id:row.id})}>认领至{project.name}</Button></p>))}
      </details></> : <div className="flex flex-wrap gap-3">{topics.data?.map(t =>
        <Button key={t.id} variant="outline" onClick={() => setTopicId(t.id)}>{t.name}</Button>)}</div>}
    <form className="flex max-w-md gap-2" onSubmit={e => {e.preventDefault(); create.mutate()}}>
      <Input aria-label="新项目名称" placeholder="新项目名称，默认「我的创作」" value={name} maxLength={128} onChange={e => setName(e.target.value)}/>
      <Button disabled={create.isPending}>创建项目</Button></form>
    <QueryError error={topics.error || rename.error || create.error || articles.error || claim.error || jobs.error || unassigned.error}/>
  </section>
}
