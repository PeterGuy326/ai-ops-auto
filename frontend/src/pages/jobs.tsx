import { FieldSelect, SelectItem } from "@/components/ui/select"
import { useSearchParams } from "react-router-dom"
import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { JobEvidencePanel } from "@/components/job-evidence"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { platformNames } from "@/lib/article-labels"
import { evidenceLabels, localTime } from "@/lib/publication-labels"
import { Button } from "@/components/ui/button"
import { Play, RefreshCw, FileText } from "lucide-react"
import { QueryError } from "@/components/query-error"

const jobStatus: Record<string,string> = {pending:"待执行",running:"执行中",retrying:"等待重试",failed:"失败",dead:"已终止",success:"已执行"}
export default function Jobs() {
  const [params] = useSearchParams()
  const [detail, setDetail] = useState<number | null>(Number(params.get("job")) || null)
  const [account,setAccount] = useState("")
  const qc = useQueryClient()
  const { topicId } = useTopicFilter()
  const { data, isLoading, error } = useQuery({
    queryKey: ["jobs", { topic_id: topicId ?? null }],
    queryFn: () => api.jobs(topicId),
  })
  const topicsQ = useQuery({ queryKey: ["topics"], queryFn: () => api.topics() })
  const accounts = useQuery({queryKey:["accounts",topicId],queryFn:()=>api.accounts(topicId)})
  const exports = useQuery({queryKey:["exports",topicId],queryFn:()=>api.exports(topicId!),enabled:!!topicId})
  const visible = data?.filter(j=>!account || j.account_id===Number(account))
  const selectedJob = visible?.find(j => j.id === detail)
  const accountName = (id:number) => {
    const a=accounts.data?.find(row=>row.id===id)
    return a ? a.nickname+" · "+(a.profile?.platform_identifier || "#"+id) : "#"+id
  }
  const topicMap = new Map(topicsQ.data?.map((t) => [t.id, t]) ?? [])
  const currentTopic = topicId ? topicMap.get(topicId) : null

  const runMut = useMutation({
    mutationFn: (id: number) => api.runJob(id),
    onSuccess: async (_,id) => {
      await Promise.all([qc.invalidateQueries({queryKey:["jobs"]}), qc.invalidateQueries({queryKey:["job-evidence",id]})])
    },
  })
  const collectMut = useMutation({
    mutationFn: (id: number) => api.collectMetrics(id),
    onSuccess: (_,id) => qc.invalidateQueries({queryKey:["job-evidence",id]}),
  })

  const exported = exports.data?.filter(r=>!account || r.account_id===Number(account)) ?? []
  return <><div className="page-heading"><div><h1>发布记录</h1><p className="subtitle">{currentTopic?.name ?? "全部项目"} · 平台回执和指标</p></div>
    <FieldSelect compact label="按账号查看" value={account || "all"} onValueChange={value => { setAccount(value === "all" ? "" : value); setDetail(null) }}>
      <SelectItem value="all">全部账号</SelectItem>{accounts.data?.map(a=><SelectItem value={String(a.id)} key={a.id}>{accountName(a.id)}</SelectItem>)}</FieldSelect></div>
    <QueryError error={error ?? exports.error ?? accounts.error ?? runMut.error ?? collectMut.error}/>
    {collectMut.data?.skipped && <p role="status">任务 #{collectMut.variables} · {collectMut.data.reason || "暂无可核实读数"}</p>}
    <section className="panel"><div className="panel-heading"><h2>发布结果</h2><span className="meta">{visible?.length ?? 0} 条任务</span></div>
      <div className="record-list">{visible?.map(j=><div className="record-item result-row" key={j.id}><button className="record-open" onClick={()=>setDetail(j.id)}>
        <span className={"channel-symbol "+j.platform}><FileText/></span><span><strong>{j.title}</strong><small>{platformNames[j.platform] ?? j.platform} · {accountName(j.account_id)} · #{j.id} · {j.backfill?"历史回填":"系统任务"}</small>
        <small>尝试 {j.attempts} 次{j.started_at && " · "+localTime(j.started_at).toLocaleString("zh-CN")}</small></span></button>
        <span className={"auth-state "+(j.needs_review?"pending":j.status==="success"?"connected":"")}>{j.needs_review?"待人工核对":j.visibility!=="unconfirmed" && evidenceLabels[j.visibility] || jobStatus[j.status] || j.status}</span>
        <div className="record-actions">{j.platform_url && <a className="link-button" href={j.platform_url} target="_blank" rel="noreferrer">查看作品</a>}
          <Button variant="outline" size="sm" onClick={()=>setDetail(j.id)}>核对与复盘</Button>
          <Button variant="ghost" size="sm" aria-label={"运行任务 "+j.id} title="运行任务" disabled={runMut.isPending || !["pending","retrying"].includes(j.status)} onClick={()=>runMut.mutate(j.id)}><Play size={16}/></Button>
          <Button variant="ghost" size="sm" aria-label={"采集指标 "+j.id} title="采集指标" disabled={collectMut.isPending} onClick={()=>collectMut.mutate(j.id)}><RefreshCw size={16}/></Button>
        </div></div>)}</div>{!visible?.length && <div className="menu-empty"><FileText aria-hidden="true"/><h2>{isLoading ? "正在载入…" : account ? "这个账号暂无发布任务" : "暂无发布任务"}</h2>
        {!isLoading && (account ? <Button variant="outline" size="sm" onClick={()=>setAccount("")}>查看全部账号</Button> : <p>发布任务建立后，可在这里核对回执和作品指标。</p>)}</div>}</section>
    {exported.length>0 && <section className="panel recent-panel"><div className="panel-heading"><h2>本地导出</h2></div><div className="record-list">{exported.map(r=><div key={r.id} className="record-item"><div><strong>{r.title}</strong><small>{accountName(r.account_id)} · {localTime(r.created_at).toLocaleString("zh-CN")} · 稿件版本 {r.version}</small></div></div>)}</div></section>}
    <Dialog open={!!selectedJob} onOpenChange={next=>{if(!next)setDetail(null)}}><DialogContent className="studio-dialog" aria-describedby={undefined}><DialogTitle>核对与复盘</DialogTitle>
      {selectedJob && <JobEvidencePanel key={selectedJob.id} id={selectedJob.id} revision={[selectedJob.status,selectedJob.attempts,selectedJob.finished_at,selectedJob.visibility].join("/")}/>}</DialogContent></Dialog>
  </>
}
