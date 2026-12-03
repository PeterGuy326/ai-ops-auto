import { useState, type FormEvent } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link, useSearchParams } from "react-router-dom"
import { api, type NewsBinding, type NewsCandidate, type NewsPolicy, type NewsRules, type NewsRun } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { QueryError } from "@/components/query-error"
import { SubscriptionSources } from "@/components/news-subscription-sources"
import { CandidateAngles } from "@/components/candidate-angles"
import { GitHubAccountPanel } from "@/components/github-account"

const panel = "space-y-4 rounded-xl border bg-card p-5"
const field = "grid gap-1.5 text-sm font-medium"
const area = "min-h-20 rounded-md border border-input bg-background p-2 font-normal"
const muted = "text-sm text-muted-foreground"
const labels = {pending:"待确认", approved:"已批准", skipped:"已跳过"}

type Reload = () => Promise<unknown>

function ManualForm({topicId, reload}: {topicId:number; reload:Reload}) {
  const [title,setTitle] = useState("")
  const [summary,setSummary] = useState("")
  const [url,setUrl] = useState("")
  const add = useMutation({mutationFn: () => api.addNewsCandidate(topicId,{title,summary,url}), onSuccess: async () => {
    setTitle(""); setSummary(""); setUrl(""); await reload()
  }})
  return <details className={panel}><summary className="cursor-pointer font-semibold">手填选题</summary>
    <form className="space-y-3" onSubmit={e=>{e.preventDefault();add.mutate()}}>
      <label className={field}>选题标题<Input required maxLength={256} value={title} onChange={e=>setTitle(e.target.value)}/></label>
      <label className={field}>说明或待核实的材料<textarea className={area} value={summary} maxLength={16000} onChange={e=>setSummary(e.target.value)}/></label>
      <label className={field}>来源链接（选填）<Input type="url" value={url} onChange={e=>setUrl(e.target.value)}/></label>
      <Button disabled={add.isPending || !title.trim()}>加入待确认选题</Button>
      <QueryError error={add.error}/>{add.isSuccess && <p role="status" className={muted}>已加入本项目选题池。</p>}
    </form></details>
}

function SelectionRules({topicId,rules,reload,open}: {topicId:number;rules:NewsRules;reload:Reload;open:boolean}) {
  const [criteria,setCriteria] = useState(rules.criteria)
  const [words,setWords] = useState(rules.keywords.join("，"))
  const save = useMutation({mutationFn:()=>api.saveNewsRules(topicId,{
    criteria,keywords:words.split(/[，,\n]/).map(v=>v.trim()).filter(Boolean),
  }),onSuccess:reload})
  return <details className={panel} open={open || undefined}><summary className="cursor-pointer font-semibold">选题依据与排序词</summary>
    <form className="space-y-3" onSubmit={e=>{e.preventDefault();save.mutate()}}>
      <label className={field}>批准选题时参考的依据<textarea className={area} value={criteria} maxLength={12000} onChange={e=>setCriteria(e.target.value)}/></label>
      <label className={field}>优先排序词（逗号分隔）<Input value={words} onChange={e=>setWords(e.target.value)}/></label>
      <Button disabled={save.isPending}>保存选题规则</Button><QueryError error={save.error}/>
      {save.isSuccess && <p role="status" className={muted}>已按新规则排列选题。</p>}
    </form></details>
}

function Bindings({topicId,binding,reload,open}: {topicId:number;binding:NewsBinding;reload:Reload;open:boolean}) {
  const [group,setGroup] = useState(binding.group)
  const [roles,setRoles] = useState(Object.entries(binding.roles).map(([name,role])=>name+"："+role).join("\n"))
  const [recipient,setRecipient] = useState(binding.recipient)
  const [repository,setRepository] = useState(binding.repository)
  const save = useMutation({mutationFn:async ()=>{
    const staff:Record<string,string> = Object.create(null)
    for (const line of roles.split("\n").filter(row=>row.trim())) {
      const match = /^([^：:]+)[：:](.+)$/.exec(line)
      if (!match || !match[1].trim() || !match[2].trim()) throw new Error("请按「成员名：角色」逐行填写。")
      const name = match[1].trim()
      if (name in staff) throw new Error("同一成员只能填写一次。")
      staff[name] = match[2].trim()
    }
    return api.saveNewsBinding(topicId,{group:group.trim(),roles:staff,recipient:recipient.trim(),repository:repository.trim()})
  },onSuccess:async()=>{await Promise.all([reload(),client.invalidateQueries({queryKey:["github-account",topicId]}),
    client.invalidateQueries({queryKey:["news-collaboration",topicId]})])}})
  const sync = useMutation({mutationFn:()=>api.syncProjectHandoffs(topicId),onSuccess:reload})
  const client = useQueryClient()
  const github = useMutation({mutationFn:()=>api.syncProjectGithub(topicId),onSuccess:data=>client.setQueryData(["github-account",topicId],data)})
  return <details className={panel} open={open || undefined}><summary className="cursor-pointer font-semibold">项目协作与 GitHub</summary>
    <form className="space-y-3" onSubmit={e=>{e.preventDefault();save.mutate()}}>
      <label className={field}>Orca 群名<Input value={group} onChange={e=>setGroup(e.target.value)}/></label>
      <label className={field}>成员名与角色（每行一组，用冒号分隔）<textarea className={area} value={roles} onChange={e=>setRoles(e.target.value)}/></label>
      <label className={field}>接收交接的成员名<Input value={recipient} onChange={e=>setRecipient(e.target.value)}/></label>
      <label className={field}>GitHub 仓库<Input placeholder="owner/repository" value={repository} onChange={e=>setRepository(e.target.value)}/></label>
      <Button disabled={save.isPending}>保存项目绑定</Button><QueryError error={save.error}/>
      {save.isSuccess && <p role="status" className={muted}>已保存本项目绑定。</p>}
    </form>
    {binding.recipient && <div className="space-y-2"><p className={muted}>成员在交接主题中填写本页的选题编号，核对后即可同步到对应选题。</p>
      <Button variant="outline" disabled={sync.isPending} onClick={()=>sync.mutate()}>同步 Orca 交接</Button>
      <QueryError error={sync.error}/>{sync.isSuccess && <p role="status" className={muted}>已核对交接记录。</p>}</div>}
    {binding.repository && <div><Button variant="outline" disabled={github.isPending} onClick={()=>github.mutate()}>同步绑定仓库</Button><QueryError error={github.error}/></div>}
    <GitHubAccountPanel topicId={topicId}/>
  </details>
}

function LegacyImport({topicId,reload}: {topicId:number;reload:Reload}) {
  const [open,setOpen] = useState(false)
  const preview = useQuery({queryKey:["news-import",topicId],queryFn:()=>api.previewOldNews(topicId),enabled:open})
  const claim = useMutation({mutationFn:()=>api.claimOldNews(topicId),onSuccess:async()=>{await preview.refetch();await reload()}})
  const p = preview.data
  return <details className={panel} onToggle={e=>setOpen(e.currentTarget.open)}><summary className="cursor-pointer font-semibold">认领旧科技订阅</summary>
    <QueryError error={preview.error || claim.error}/>
    {p && <>{p.owner && p.owner!==topicId ? <p>已有其他项目认领。</p> : p.exists ? <div className="space-y-2"><p>旧账本有 {p.sources} 个来源、{p.stories} 条历史原文。{p.owner ? "本项目已认领。" : "确认后复制到当前项目，原账本会保留。"}</p>
      <ul className={muted}>{p.feeds.map(f=><li key={f.name}>{f.name} · {f.enabled ? "已启用" : "已暂停"}</li>)}</ul></div> : <p>没有可认领的旧账本。</p>}
      {p.exists && !p.owner && <Button variant="outline" disabled={claim.isPending} onClick={()=>claim.mutate()}>确认认领到当前项目</Button>}</>}
  </details>
}

const modes: Record<NewsPolicy["mode"],string> = {
  guided: "作者在场，手动指定和确认",
  pinned: "只处理一个指定题",
  autonomous: "作者不在，按路线送审",
}
const states: Record<string,string> = {
  paused:"等待作者指定", actionable:"有待处理选题", waiting_review:"等待人工确认", empty:"今日无符合路线的题",
  degraded:"订阅源部分不可用", error:"运行失败", idle:"无待处理工作", review:"已进入审核队列", draft:"已生成本地草稿",
}

function Automation({topicId,policy,candidates,poll,run,reload}: {
  topicId:number; policy:NewsPolicy; candidates:NewsCandidate[]; poll:NewsRun; run:NewsRun; reload:Reload
}) {
  const cache = useQueryClient()
  const [mode,setMode] = useState(policy.mode)
  const [candidate,setCandidate] = useState(policy.candidate_id ?? "")
  const [automationId,setAutomationId] = useState(policy.automation_id ?? "")
  const health = useQuery({queryKey:["news-automation",topicId],queryFn:()=>api.newsAutomation(topicId),refetchInterval:60_000})
  const save = useMutation({mutationFn:()=>api.saveNewsPolicy(topicId,{mode,candidate_id:candidate || null,automation_id:automationId.trim() || null}),
    onSuccess:async()=>{await reload();await cache.invalidateQueries({queryKey:["news-automation",topicId]})}})
  const format = (time?:string|number)=>time ? new Date(time).toLocaleString("zh-CN",{hour12:false}) : "尚无记录"
  const status = health.data
  return <details className={panel} open={policy.mode==="autonomous" || undefined}>
    <summary className="cursor-pointer font-semibold">运行方式与健康</summary>
    {status && <p className={muted}>Orca · {{unbound:"未绑定",disabled:"已停用",enabled:"已启用",unavailable:"无法读取"}[status.state]}
      {status.agent && " · "+status.agent}{status.schedule && " · "+status.schedule}{status.last && " · "+format(status.last)}
      {status.last_status && " · "+status.last_status}{status.overdue && " · 已超过预定唤醒时间"}</p>}
    {status?.workspace && <p className={muted+" break-all"}>工作目录 · {status.workspace}</p>}
    <p className={muted}>最近轮询 · {format(poll.at)}{poll.status && " · "+(states[poll.status] ?? poll.status)}</p>
    <p className={muted}>最近处理 · {format(run.at)}{run.status && " · "+(states[run.status] ?? run.status)}</p>
    <form className="space-y-3" onSubmit={e=>{e.preventDefault();save.mutate()}}>
      <label className={field}>项目运行方式<select className="rounded border bg-background p-2" value={mode}
        onChange={e=>setMode(e.target.value as NewsPolicy["mode"])}>
        {Object.entries(modes).map(([value,label])=><option key={value} value={value}>{label}</option>)}
      </select></label>
      {mode==="pinned" && <label className={field}>指定选题<select className="rounded border bg-background p-2"
        value={candidate} onChange={e=>setCandidate(e.target.value)}>
        <option value="">请选择</option>{candidates.filter(item=>item.status!=="skipped").map(item=><option key={item.id} value={item.id}>{item.title}</option>)}
      </select></label>}
      <label className={field}>Orca 自动化 ID（选填）<Input value={automationId} onChange={e=>setAutomationId(e.target.value)}/></label>
      <Button disabled={save.isPending || (mode==="pinned" && !candidate)}>保存项目运行方式</Button>
    </form>
    <QueryError error={health.error || save.error}/>
  </details>
}

function QuickDraft({topicId,item,reload}: {topicId:number;item:NewsCandidate;reload:Reload}) {
  const cache = useQueryClient()
  const draft = useMutation({mutationFn:()=>api.quickNewsDraft(topicId,item.id),onSuccess:async()=>{
    await Promise.all([reload(),cache.invalidateQueries({queryKey:["articles"]}),cache.invalidateQueries({queryKey:["series",topicId]})])
  }})
  const id = item.draft_id ?? draft.data?.article_id
  return <div className="space-y-2">
    {id ? <Link className="link-button" to={`/articles/${id}?topic=${topicId}&view=detail`}>预览本地母稿</Link>
      : <Button size="sm" disabled={draft.isPending} onClick={()=>draft.mutate()}>
        {draft.isPending ? "模型正在写母稿…" : "快速生成草稿"}</Button>}
    <QueryError error={draft.error}/>
    {!id && <CandidateAngles topicId={topicId} candidateId={item.id}/>}
  </div>
}

export function ProjectNews({topicId}: {topicId:number}) {
  const client = useQueryClient()
  const [params] = useSearchParams()
  const [filter,setFilter] = useState<NewsCandidate["status"]|"all">("all")
  const desk = useQuery({queryKey:["news-desk",topicId],queryFn:()=>api.projectNews(topicId),refetchInterval:30_000})
  const stats = useQuery({queryKey:["series",topicId],queryFn:()=>api.series(topicId)})
  const reload = ()=>client.invalidateQueries({queryKey:["news-desk",topicId]})
  const scan = useMutation({mutationFn:()=>api.scanProjectNews(topicId),onSuccess:reload})
  const decide = useMutation({mutationFn:({code,status,requestDraft}:{code:string;status:NewsCandidate["status"];requestDraft?:boolean})=>
    api.decideNewsCandidate(topicId,code,status,requestDraft),onSuccess:reload})
  const data = desk.data
  if (!data) return desk.error ? <QueryError error={desk.error}/> : <p role="status">正在读取项目选题…</p>
  const items = data.candidates.filter(item=>filter==="all" || item.status===filter)
  const stamp = (date:string)=>new Date(date).toLocaleString("zh-CN",{hour12:false})
  function apply(e:FormEvent<HTMLSelectElement>) {setFilter(e.currentTarget.value as typeof filter)}
  return <section className="mx-auto max-w-6xl space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-3"><h1 className="text-2xl font-semibold">项目选题工作台</h1>
      <Button variant="outline" disabled={scan.isPending || !data.feeds.some(f=>f.enabled)} onClick={()=>scan.mutate()}>{scan.isPending ? "抓取中…" : "抓取一次订阅"}</Button></header>
    <QueryError error={desk.error || scan.error}/>
    {scan.data && <p role="status" className={muted}>本轮匹配 {scan.data.found} 条原文，新增 {scan.data.inserted} 条选题。{Object.keys(scan.data.errors).length>0 && "部分来源抓取失败，详情见来源状态。"}</p>}
    <div className="grid items-start gap-5 lg:grid-cols-[3fr_2fr]">
      <div className="min-w-0 space-y-4"><ManualForm topicId={topicId} reload={reload}/>
        <section className={panel}><header className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-lg font-semibold">选题池</h2>
          <label className={field}>状态<select className="rounded border bg-background px-2 py-1" value={filter} onChange={apply}>
            <option value="all">全部</option>{Object.entries(labels).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label></header>
          {data.rules.criteria && <p className="whitespace-pre-wrap text-sm">选题依据 · {data.rules.criteria}</p>}
          {!items.length && <p className={muted}>{data.poll.message ?? "暂无符合条件的选题。"}</p>}
          {items.length > 0 && data.poll.status==="empty" && <p className={muted}>{data.poll.message}</p>}
          <ul className="divide-y">{items.map(item=><li className="space-y-2 py-4" key={item.id}>
            <p className={muted}>{labels[item.status]} · {item.source} · <code className="break-all">{item.id}</code></p>
            <h3 className="font-semibold">{item.url ? <a className="underline" href={item.url} target="_blank" rel="noreferrer">{item.title}</a> : item.title}</h3>
            {item.summary && <details><summary className="cursor-pointer text-sm">查看选题材料</summary><p className="mt-2 whitespace-pre-wrap break-words text-sm">{item.summary}</p></details>}
            {item.recommended && <p className={muted}>{item.offered_at ? "已送审" : "符合路线"} · 最大占比缺口 {item.priority} 个百分点</p>}
            {item.selection && <p className={muted}>{item.selection.series.map(tag=>stats.data?.series.find(row=>row.id===tag)?.name ?? tag).join("、")}
              {item.selection.series.length > 0 && " · "}{item.selection.reason}</p>}
            {item.matches.length>0 && <p className={muted}>命中排序词 · {item.matches.join("、")}</p>}
            {Object.entries(item.handoffs).map(([author,note])=><p className="whitespace-pre-wrap text-sm" key={author}>{author} · {note}</p>)}
            {!item.id.startsWith("orca-") && <div className="flex flex-wrap gap-2">
              {(item.status==="pending" ? ["approved","skipped"] as const : ["pending"] as const).map(status=><Button size="sm" variant="outline" disabled={decide.isPending} key={status}
                onClick={()=>decide.mutate({code:item.id,status})}>{{approved:"批准选题",skipped:"跳过",pending:"重新待确认"}[status]}</Button>)}
              {item.status==="pending" && item.recommended && item.offered_at && <Button size="sm" variant="outline"
                disabled={decide.isPending} onClick={()=>decide.mutate({code:item.id,status:"approved",requestDraft:true})}>批准并排队出稿</Button>}
            </div>}
            {decide.variables?.code===item.id && <QueryError error={decide.error}/>}
            {item.status==="approved" && <QuickDraft topicId={topicId} item={item} reload={reload}/>}
          </li>)}</ul>
        </section></div>
      <aside className="min-w-0 space-y-4">
        <Automation key={topicId} topicId={topicId} policy={data.policy} candidates={data.candidates} poll={data.poll} run={data.run} reload={reload}/>
        <SubscriptionSources feeds={data.feeds} stamp={stamp} topicId={topicId}/>
        <SelectionRules topicId={topicId} rules={data.rules} reload={reload} open={params.get("section")==="rules"}/>
        {(data.collaboration_enabled || params.get("section")==="team") &&
          <Bindings topicId={topicId} binding={data.binding} reload={reload} open={params.get("section")==="team"}/>}
        <LegacyImport topicId={topicId} reload={reload}/>
      </aside>
    </div></section>
}
