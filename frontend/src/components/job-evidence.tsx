import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link } from "react-router-dom"
import { api } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { QueryError } from "@/components/query-error"

export const evidenceLabels: Record<string, string> = { draft: "平台草稿", submitted: "平台已接收", in_review: "平台审核中", public: "已公开",
  rejected: "平台拒绝", unconfirmed: "待核对", missing: "尚无任务", queued: "待采集", claimed: "采集中", succeeded: "已采集", failed: "采集失败" }
const windows: Record<number, string> = { 3600: "1 小时", 86400: "24 小时", 604800: "7 天" }

export function JobEvidencePanel({ id, revision }: { id: number; revision?: string }) {
  const client = useQueryClient()
  const key = ["job-evidence", id, revision]
  const evidence = useQuery({ queryKey: key, queryFn: () => api.jobEvidence(id) })
  const [seconds, setSeconds] = useState(86400)
  const comparison = useQuery({ queryKey: ["job-comparison", id, seconds], queryFn: () => api.jobComparison(id, seconds) })
  const [visibility, setVisibility] = useState("unconfirmed")
  const [note, setNote] = useState("")
  const [url, setUrl] = useState("")
  const [postId, setPostId] = useState("")
  const save = useMutation({ mutationFn: () => api.observe(id, { visibility, evidence: note, post_id: postId.trim() || null, url: url.trim() || null }),
    onSuccess: () => { setNote(""); void client.invalidateQueries({ queryKey: key }); void client.invalidateQueries({queryKey:["jobs"]}) } })
  const report = evidence.data
  return <Card><CardHeader><CardTitle>任务 #{id} · 回执与指标</CardTitle></CardHeader><CardContent className="space-y-4 text-sm">
    <QueryError error={evidence.error || save.error || comparison.error}/>
    {report && <>
      <p>{report.platform} · 账号 #{report.account_id} · {evidenceLabels[report.visibility]} · 平台作品 ID {report.post_id || report.observations[0]?.post_id || "待确认"}</p>
      {report.url && <a href={report.url} rel="noreferrer" target="_blank" className="underline">查看平台回执链接</a>}
      {report.receipt_stage && <p>平台回执阶段 · {report.receipt_stage}</p>}
      {report.finished_at && <p>任务结束于 {report.finished_at} UTC</p>}
      {report.error && !(report.error === "unknown" && report.visibility !== "unconfirmed") && <p role="status">{report.error}</p>}
      {report.outcome_uncertain && report.visibility === "unconfirmed" && <p>提交结果未知，请先到本人账号核对作品。</p>}
      <ul className="divide-y">{report.windows.map(w => <li key={w.seconds} className="py-2">
        <b>{windows[w.seconds] ?? w.seconds + " 秒"}</b> · {w.status === "queued" && w.due_at && Date.parse(w.due_at+"Z") > Date.now() ? "未到采集时间" : evidenceLabels[w.status] ?? w.status} {w.counts ? "·" : ""} {w.counts
          ? "阅读 " + w.counts.views + "，赞 " + w.counts.likes + "，评论 " + w.counts.comments + "，分享 " + w.counts.shares
          : w.status === "missing" ? "" : w.reason || "等待采集结果"}
        {w.due_at && <div>计划采集 · {new Date(w.due_at+"Z").toLocaleString()}</div>}
        {w.counts && <div>数据来源 · {report.platform} / {w.publisher || "平台采集器"} / {w.source === "scheduled" ? "定时采集" : w.source}
          {w.collected_at && " · "+new Date(w.collected_at+"Z").toLocaleString()}</div>}</li>)}</ul>
      <details><summary className="cursor-pointer">登记人工核对</summary><form className="mt-3 max-w-xl space-y-2"
        onSubmit={e => { e.preventDefault(); save.mutate() }}>
        <Label htmlFor="visibility">平台状态</Label><select id="visibility" className="block rounded border bg-background p-2" value={visibility} onChange={e => setVisibility(e.target.value)}>
          {["unconfirmed", "draft", "in_review", "public", "rejected"].map(s => <option key={s} value={s}>{evidenceLabels[s]}</option>)}</select>
        <Label htmlFor="observed-id">核对到的作品 ID</Label><Input id="observed-id" value={postId} onChange={e => setPostId(e.target.value)}/>
        <Label htmlFor="observed-url">作品链接</Label><Input id="observed-url" type="url" value={url} onChange={e => setUrl(e.target.value)}/>
        <Label htmlFor="evidence-note">核对依据</Label><Textarea id="evidence-note" required maxLength={2000} value={note} onChange={e => setNote(e.target.value)}/>
        <Button disabled={save.isPending || !note.trim()}>保存核对记录</Button></form></details>
      {report.observations.map(o => <div key={o.id} className="border-l-2 pl-3">
        <p>{o.checked_at.replace("T", " ")} UTC · {evidenceLabels[o.visibility]} · {o.post_id || o.url}</p><p>{o.evidence}</p></div>)}
      <details><summary className="cursor-pointer">同账号复盘</summary><div className="mt-2 space-y-2">
        <select aria-label="复盘观察窗口" className="rounded border bg-background p-2" value={seconds} onChange={e => setSeconds(Number(e.target.value))}>
          {Object.entries(windows).map(([s, name]) => <option key={s} value={s}>{name}</option>)}</select>
        {comparison.data?.entries?.map(row => <p key={row.job}><Link className="underline" to={"/articles/" + row.article}>{row.title}</Link>
          {" · 作品 " + row.post_id + " · 阅读 " + row.views + " · 评论 " + row.comments}</p>)}
        <p>{comparison.data?.reason || comparison.data?.hypothesis}</p></div></details>
    </>}
  </CardContent></Card>
}
