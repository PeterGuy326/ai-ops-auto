import { FieldSelect, SelectItem } from "@/components/ui/select"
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

import { evidenceLabels } from "@/lib/publication-labels"
import { DashboardCounts } from "@/components/dashboard-counts"

const windows: Record<number, string> = { 3600: "1 小时", 86400: "24 小时", 604800: "7 天" }

export function JobEvidencePanel({ id, revision }: { id: number; revision?: string }) {
  const client = useQueryClient()
  const key = ["job-evidence", id, revision]
  const evidence = useQuery({ queryKey: key, queryFn: () => api.jobEvidence(id) })
  const [seconds, setSeconds] = useState(86400)
  const [reference, setReference] = useState<number>()
  const [comparing, setComparing] = useState(false)
  const comparison = useQuery({ queryKey: ["job-comparison", id, seconds, reference, revision],
    queryFn: () => api.jobComparison(id, seconds, reference), enabled: comparing })
  const pair = comparison.data
  const selected = pair?.entries?.[1]?.job
  const submit = useMutation({ mutationFn: () => api.saveComparisonCandidate(id, seconds, selected!, pair!.digest!),
    onSuccess: candidate => client.invalidateQueries({queryKey:["news-desk",candidate.topic_id]}) })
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
        <b>{windows[w.seconds] ?? w.seconds + " 秒"}</b> · {w.status === "queued" && w.due_at && Date.parse(w.due_at+"Z") > evidence.dataUpdatedAt ? "未到采集时间" : evidenceLabels[w.status] ?? w.status} {w.counts ? "·" : ""} {w.counts
          ? "阅读 " + w.counts.views + "，赞 " + (w.counts.likes ?? "未提供") + "，评论 " + (w.counts.comments ?? "未提供") + "，分享 " + (w.counts.shares ?? "未提供")
          : w.status === "missing" ? "" : w.reason || "等待采集结果"}
        {w.due_at && <div>计划采集 · {new Date(w.due_at+"Z").toLocaleString()}</div>}
        {w.counts && <div>数据来源 · {report.platform} / {w.publisher || "平台采集器"} / {w.source === "scheduled" ? "定时采集" : w.source}
          {w.collected_at && " · "+new Date(w.collected_at+"Z").toLocaleString()}</div>}</li>)}</ul>
      <DashboardCounts id={id} report={report}/>
      <details><summary className="cursor-pointer">登记人工核对</summary><form className="mt-3 max-w-xl space-y-2"
        onSubmit={e => { e.preventDefault(); save.mutate() }}>
        <Label htmlFor="visibility">平台状态</Label><FieldSelect id="visibility" value={visibility} onValueChange={setVisibility}>
          {["unconfirmed", "draft", "in_review", "public", "rejected"].map(s => <SelectItem key={s} value={s}>{evidenceLabels[s]}</SelectItem>)}</FieldSelect>
        <Label htmlFor="observed-id">核对到的作品 ID</Label><Input id="observed-id" value={postId} onChange={e => setPostId(e.target.value)}/>
        <Label htmlFor="observed-url">作品链接</Label><Input id="observed-url" type="url" value={url} onChange={e => setUrl(e.target.value)}/>
        <Label htmlFor="evidence-note">核对依据</Label><Textarea id="evidence-note" required maxLength={2000} value={note} onChange={e => setNote(e.target.value)}/>
        <Button disabled={save.isPending || !note.trim()}>保存核对记录</Button></form></details>
      {report.observations.map(o => <div key={o.id} className="border-l-2 pl-3">
        <p>{o.checked_at.replace("T", " ")} UTC · {evidenceLabels[o.visibility]} · {o.post_id || o.url}</p><p>{o.evidence}</p></div>)}
      <details onToggle={event => setComparing(event.currentTarget.open)}><summary className="cursor-pointer">同账号复盘</summary><div className="mt-2 space-y-3">
        <Label htmlFor="comparison-seconds">复盘观察窗口</Label>
        <FieldSelect id="comparison-seconds" disabled={submit.isPending} value={String(seconds)} onValueChange={value => { setSeconds(Number(value)); setReference(undefined); submit.reset() }}>
          {Object.entries(windows).map(([s, name]) => <SelectItem key={s} value={s}>{name}</SelectItem>)}</FieldSelect>
        {!!pair?.options.length && <><Label htmlFor="comparison-reference">参照作品</Label>
          <FieldSelect id="comparison-reference" placeholder="选择作品" disabled={submit.isPending}
            value={String(selected ?? "")} onValueChange={value => {setReference(Number(value)); submit.reset()}}>
            {pair.options.map(item => <SelectItem key={item.job} value={String(item.job)}>{item.title} · {item.post_id}</SelectItem>)}
          </FieldSelect></>}
        {comparison.isLoading && <p role="status">正在读取同窗指标…</p>}
        {pair?.reason && <p role="status">{pair.reason}</p>}
        {pair?.entries && <div className="grid gap-3 sm:grid-cols-2">{pair.entries.map((row, i) => <div className="space-y-1 rounded-md border p-3" key={row.job}>
          <h4 className="font-medium">{i ? "参照作品" : "本次作品"} · <Link className="underline" to={"/articles/" + row.article + "?topic=" + pair.topic_id}>{row.title}</Link></h4>
          <p className="break-all">作品 {row.post_id} {row.platform_url?.startsWith("https://") && <a href={row.platform_url} target="_blank" rel="noreferrer" className="underline">平台链接</a>}</p>
          <p>阅读 {row.views} · 点赞 {row.likes ?? "未提供"} · 评论 {row.comments ?? "未提供"} · 分享 {row.shares ?? "未提供"}</p>
          <p className="text-muted-foreground">指标 #{row.metric_id} · {row.publisher || row.platform} / {row.source === "dashboard" ? "人工后台读数" : row.source === "scheduled" ? "定时采集" : row.source}
            <br/>{new Date(row.collected_at + "Z").toLocaleString()} 采集</p>
        </div>)}</div>}
        {pair?.hypothesis && <><p><b>下一条选题假设</b> · {pair.hypothesis}</p>
          <Button variant="outline" disabled={!pair.digest || !selected || submit.isPending || submit.isSuccess} onClick={() => submit.mutate()}>
            {submit.isPending ? "正在保存…" : "加入本项目选题池"}</Button>
          <QueryError error={submit.error}/>
          {submit.data && <p role="status">已记录这组作品的复盘依据。
            <Link className="underline" to={"/news?topic=" + submit.data.topic_id}>查看本项目选题池</Link></p>}</>}
      </div></details>
    </>}
  </CardContent></Card>
}
