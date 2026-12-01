import { FieldSelect, SelectItem } from "@/components/ui/select"
import { useSearchParams } from "react-router-dom"
import { useEffect, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api, type ArticleDetail, type ProjectPlan } from "@/lib/api"
import { localTime, planLabels } from "@/lib/publication-labels"
import { platformNames } from "@/lib/article-labels"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { QueryError } from "@/components/query-error"

type Review = {
  approval_id: string; state: string; planned_for: string; plan_digest: string;
  targets: { platform: string; account_display: string; account_id: number; approved_external_account_id?: string; execution: {renderer: {publisher_kind: string; renderer_id: string}} }[];
  content: { content_id: number; title: string; body: string; assets: { asset_id: number; sha256: string; asset_type: string; storage_suffix: string }[] };
}

async function contract<T>(path: string, token: string, key?: string, payload?: unknown): Promise<T> {
  const headers: Record<string, string> = { Authorization: "Bearer " + token }
  if (key) { headers["Idempotency-Key"] = key; headers["Content-Type"] = "application/json" }
  const res = await fetch("/api/v1/" + path, { method: key ? "POST" : "GET", headers, redirect: "error",
    cache: "no-store", body: key ? JSON.stringify(payload) : undefined })
  const data = await res.json()
  if (!res.ok) throw new Error(data.error?.message || "发布计划请求失败（" + res.status + "）")
  return data as T
}


function SnapshotCover({review, token}:{review:Review; token:string}) {
  const image = review.content.assets.find(a=>a.asset_type==="image")
  const [src,setSrc] = useState("")
  useEffect(()=>{
    if (!image) return
    const controller = new AbortController()
    let url = ""
    async function load(){
      const res = await fetch("/api/v1/approval-requests/"+review.approval_id+"/assets/"+image!.asset_id,{
        headers:{Authorization:"Bearer "+token},cache:"no-store",redirect:"error",signal:controller.signal})
      if(!res.ok) return
      const blob = await res.blob()
      if(!controller.signal.aborted){url=URL.createObjectURL(blob);setSrc(url)}
    }
    void load().catch(()=>{})
    return ()=>{controller.abort();if(url)URL.revokeObjectURL(url)}
  },[image,review.approval_id,token])
  return src ? <img className="article-banner" src={src} alt="送审快照配图"/> : null
}

export function EditionApproval({ article, issue, plan }: { article: ArticleDetail; issue?: string; plan?: ProjectPlan }) {
  const client = useQueryClient()
  const refreshPlans = () => client.invalidateQueries({queryKey:["project-plans",article.topic_id]})
  const key = ["edition-approvals", article.id]
  const requests = useQuery({ queryKey: key, queryFn: () => api.editionApprovals(article.id) })
  const accounts = useQuery({ queryKey: ["accounts", article.topic_id], queryFn: () => api.accounts(article.topic_id) })
  const channels = useQuery({queryKey:["news-login-options"],queryFn:api.newsLoginOptions})
  const deliveryMode = channels.data?.[article.target_platforms[0]]?.reviewed_delivery
  const [destination,setDestination] = useState("")
  const delivery = useMutation({mutationFn: () => api.exportEdition(article,Number(destination)),
    onSuccess: () => client.invalidateQueries({queryKey:["exports",article.topic_id]})})
  const [agent, setAgent] = useState("")
  const [reviewer, setReviewer] = useState("")
  const [scheduler, setScheduler] = useState("")
  const [targetIds, setTargets] = useState<number[]>([])
  const [time, setTime] = useState("")
  const [nonce, setNonce] = useState(() => crypto.randomUUID())
  const [selected, setSelected] = useState("")
  const [review, setReview] = useState<Review | null>(null)
  const [reason, setReason] = useState("")
  const [params] = useSearchParams()
  const id = plan ? requests.data?.find(r=>r.plan_id===String(plan.id))?.id ?? "" : selected || requests.data?.find(r => r.plan_id === params.get("review"))?.id || requests.data?.[0]?.id || ""
  const active = requests.data?.find(r => r.id === id)
  const schedule = useMutation({ mutationFn: () => contract<{job_ids: number[]}>(
    "publication-plans/" + active!.plan_id + "/schedule", scheduler, "edition-schedule-" + active!.plan_id,
    { plan_id: active!.plan_id }),
    onSuccess: () => { setScheduler(""); void refreshPlans(); void client.invalidateQueries({ queryKey: key })
      void client.invalidateQueries({ queryKey: ["article", article.id] }); void client.invalidateQueries({ queryKey: ["jobs"] }) } })
  const send = useMutation({
    mutationFn: async () => {
      const p = await contract<{plan_id: string}>("publication-plans", agent, nonce + "-plan",
        { content_id: article.id, account_ids: targetIds, planned_for: new Date(time).toISOString() })
      return contract<{approval_id: string}>("approval-requests", agent, nonce + "-request", { plan_id: p.plan_id })
    },
    onSuccess: r => { setAgent(""); setSelected(r.approval_id); setReview(null); setNonce(crypto.randomUUID()); void refreshPlans(); void client.invalidateQueries({queryKey: key}) },
  })
  const read = useMutation({ mutationFn: () => contract<Review>("approval-requests/" + id, reviewer),
    onSuccess: r => setReview(r.content.content_id === article.id ? r : null) })
  const decide = useMutation({ mutationFn: (d: "approved" | "rejected") =>
    contract<{state: string}>("approvals/" + review!.approval_id + "/decision", reviewer,
      crypto.randomUUID(), { expected_plan_digest: review!.plan_digest, decision: d, reason }),
    onSuccess: () => { setReviewer(""); setReview(null); setReason(""); void refreshPlans(); void client.invalidateQueries({queryKey: key}) } })
  const download = useMutation({ mutationFn: async (asset: Review["content"]["assets"][number]) => {
    const r = await fetch("/api/v1/approval-requests/" + id + "/assets/" + asset.asset_id, {
      headers: { Authorization: "Bearer " + reviewer }, redirect: "error", cache: "no-store" })
    if (!r.ok) throw new Error("读取审核素材失败")
    const url = URL.createObjectURL(await r.blob())
    const link = document.createElement("a")
    link.href = url; link.download = "素材-" + asset.asset_id + asset.storage_suffix; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  } })
  const reviewControls = <>
      {!!id && <>
        {!plan && <><Label htmlFor="edition-request">审批记录</Label>
        <FieldSelect id="edition-request" value={id} onValueChange={value => { setSelected(value); setReview(null) }}>
          {requests.data?.map(r => <SelectItem key={r.id} value={r.id}>#{r.id} · {planLabels[r.state] ?? r.state}</SelectItem>)}</FieldSelect></>}
        <Label htmlFor="edition-reviewer">审核人令牌</Label><Input id="edition-reviewer" type="password" autoComplete="off" value={reviewer} onChange={e => { setReviewer(e.target.value); setReview(null) }}/>
        <Button variant="outline" disabled={!reviewer || read.isPending} onClick={() => read.mutate()}>查看送审全文</Button>
      </>}
      {review && review.approval_id === id && (!plan || review.state==="pending" && active?.state==="approval_pending") && <div className="space-y-2 rounded-md border p-3">
        {!plan && <>
        <p className="font-medium">{review.content.title}</p>
        <p>{review.targets.map(t => t.platform + " · " + t.account_display + " #" + t.account_id + " · " + (t.approved_external_account_id || accounts.data?.find(a => a.id===t.account_id)?.profile?.platform_identifier || "") + " · " + (t.execution.renderer.renderer_id === "wechat_mp.browser.draft" ? "保存到公众号草稿箱" : t.execution.renderer.renderer_id)).join("、")} · {new Date(review.planned_for).toLocaleString()}</p>
        <div className="max-h-96 overflow-auto whitespace-pre-wrap">{review.content.body}</div>
        {review.content.assets.map(a => <Button key={a.asset_id} variant="outline" onClick={() => download.mutate(a)}>下载审核素材 #{a.asset_id}</Button>)}
</>}
        {review.state === "pending" && active?.state === "approval_pending" && <>
          <Label htmlFor="edition-reason">审批意见（退回时必填）</Label><Input id="edition-reason" value={reason} onChange={e => setReason(e.target.value)}/>
          <div className="flex gap-2"><Button disabled={decide.isPending} onClick={() => decide.mutate("approved")}>批准此稿、账号和排期</Button>
            <Button variant="outline" disabled={decide.isPending || !reason.trim()} onClick={() => decide.mutate("rejected")}>退回</Button></div></>}
      </div>}
      {active?.state === "approved" && <div className="space-y-2"><Label htmlFor="edition-scheduler">排程 Agent 令牌</Label>
        <Input id="edition-scheduler" type="password" autoComplete="off" value={scheduler} onChange={e => setScheduler(e.target.value)}/>
        <Button disabled={!scheduler || schedule.isPending} onClick={() => schedule.mutate()}>按已批准时间排程</Button></div>}
      {schedule.data && <p role="status">已建立发布任务 {schedule.data.job_ids.join("、")}</p>}
</>
  if (plan) {
    const targets = plan.account_ids.map(id=>accounts.data?.find(a=>a.id===id)?.nickname ?? "#"+id)
    const snapshot = review?.approval_id===id ? review : null
    return <div className="editing-grid"><section className="panel paper-pad review-paper"><span className="meta">{article.target_platforms.map(p=>platformNames[p] ?? p).join("、")} · 送审快照</span>
      <h2>{snapshot?.content.title ?? plan.title}</h2><p className="meta">{targets.join("、")}</p>
      {snapshot ? <><SnapshotCover review={snapshot} token={reviewer}/><div className="body-copy spaced">{snapshot.content.body}</div>
        {snapshot.content.assets.map(a=><Button key={a.asset_id} variant="outline" onClick={()=>download.mutate(a)}>下载审核素材 #{a.asset_id}</Button>)}</> :
        <p className="empty">使用审核人令牌读取本次送审的全文和配图。</p>}
      </section><aside className="panel inspector"><h2>{targets.join("、")}</h2>
      <p className="meta">{plan.account_ids.map(id=>accounts.data?.find(a=>a.id===id)?.profile?.platform_identifier || "#"+id).join("、")}</p>
      <div className="divider"/><span className="status review-status">{planLabels[plan.state] ?? plan.state}</span>
      <dl className="facts"><dt>发布计划</dt><dd>#{plan.id}</dd><dt>计划时间</dt><dd>{localTime(plan.planned_for).toLocaleString("zh-CN")}</dd>
      {snapshot && <><dt>送审目标</dt><dd>{snapshot.targets.map(t=>[t.account_display,t.approved_external_account_id,t.execution.renderer.renderer_id==="wechat_mp.browser.draft"?"保存到公众号草稿箱":t.execution.renderer.renderer_id].filter(Boolean).join(" · ")).join("、")}</dd></>}</dl>
      <div className="space-y-3">{reviewControls}</div>{requests.isSuccess && !id && <p className="meta">此计划尚无审批记录。</p>}
      <QueryError error={requests.error || accounts.error || read.error || decide.error || schedule.error || download.error}/></aside></div>
  }
  return <><div className="mt-3 space-y-2"><Label htmlFor="export-destination">素材交付账号</Label>
    <FieldSelect id="export-destination" value={destination || "none"} onValueChange={value => setDestination(value === "none" ? "" : value)}>
      <SelectItem value="none">选择目标账号</SelectItem>{accounts.data?.filter(a=>article.target_platforms.includes(a.platform)).map(a=>
      <SelectItem key={a.id} value={String(a.id)}>{a.nickname} · {a.profile?.platform_identifier || a.profile?.external_account_id || "#"+a.id}</SelectItem>)}</FieldSelect>
    <Button variant="outline" disabled={!destination || delivery.isPending} onClick={()=>delivery.mutate()}>按账号导出素材包</Button>
    {delivery.isSuccess && <p role="status">已记录本地导出</p>}<QueryError error={delivery.error}/></div>
    <details open={params.has("review") || undefined} className="mt-4 border-t pt-3"><summary className="cursor-pointer font-medium">发布审批</summary>
    <div className="mt-3 space-y-3">
      {channels.isSuccess && !deliveryMode && <p>本机尚未启用此平台的审核投递通道，可按账号导出素材包。</p>}
      {deliveryMode === "draft" && <p>本通道将获批稿件保存到指定公众号的草稿箱。</p>}
      {issue && <p role="status">{issue}</p>}
      {article.status === "draft" && deliveryMode && !issue && <fieldset disabled={send.isPending} className="space-y-2">
        <fieldset><legend>发布账号（可多选）</legend>
          {accounts.data?.filter(a => article.target_platforms.includes(a.platform)).map(a =>
            <label key={a.id} className="flex gap-2"><input type="checkbox" disabled={a.health !== "healthy"} checked={targetIds.includes(a.id)} onChange={e => {
              setTargets(e.target.checked ? [...targetIds,a.id] : targetIds.filter(id => id!==a.id)); setNonce(crypto.randomUUID())
            }}/>{a.nickname} · #{a.id} · {a.profile?.platform_identifier || a.profile?.external_account_id}
              {a.health !== "healthy" && "（请先在账号管理验证）"}</label>)}
          {!accounts.data?.some(a => article.target_platforms.includes(a.platform)) && <p>本项目尚未登记此平台账号。</p>}
        </fieldset>
        <Label htmlFor="edition-time">发布时间（本地时间）</Label><Input id="edition-time" type="datetime-local" value={time} onChange={e => { setTime(e.target.value); setNonce(crypto.randomUUID()) }}/>
        <Label htmlFor="edition-agent">计划发起人令牌</Label><Input id="edition-agent" type="password" autoComplete="off" value={agent} onChange={e => setAgent(e.target.value)}/>
        <Button variant="outline" disabled={!agent.trim() || !targetIds.length || !time || send.isPending} onClick={() => send.mutate()}>提交发布计划审核</Button>
      </fieldset>}
      {reviewControls}
      <QueryError error={channels.error || send.error || requests.error || accounts.error || read.error || decide.error || schedule.error || download.error}/>
    </div></details></>
}
