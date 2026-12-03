import { useMutation, useQueryClient } from "@tanstack/react-query"
import { post, type JobEvidence } from "@/lib/api"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"

const fields = { views: "播放或阅读", likes: "点赞", comments: "评论", shares: "分享" }

export function DashboardCounts({ id, report }: { id:number; report:JobEvidence }) {
  const client = useQueryClient()
  const save = useMutation({
    mutationFn: (form:FormData) => {
      const counts = Object.fromEntries(Object.keys(fields).map(key => [
        key, form.get(key) === "" ? null : Number(form.get(key)),
      ]))
      return post("/jobs/"+id+"/dashboard-counts", {
        ...counts, evidence:form.get("evidence"), post_id:form.get("post_id"),
        checked_at:new Date(String(form.get("checked_at"))).toISOString(),
      })
    },
    onSuccess: () => Promise.all([
      client.invalidateQueries({queryKey:["job-evidence", id]}),
      client.invalidateQueries({queryKey:["job-comparison"]}),
    ]),
  })
  return <div className="space-y-2"><details>
    <summary className="cursor-pointer">录入创作者后台作品指标</summary>
    <form className="mt-3 max-w-xl space-y-2" onSubmit={e => {
      e.preventDefault()
      save.mutate(new FormData(e.currentTarget))
    }}>
      <Label>核对到的作品 ID<Input name="post_id" required maxLength={128}
        defaultValue={report.post_id || report.observations.find(o => o.visibility === "public" && o.post_id)?.post_id || ""}/></Label>
      <Label>实际查看时间（本地时间）<Input name="checked_at" type="datetime-local" required/></Label>
      <div className="grid grid-cols-2 gap-2">{Object.entries(fields).map(([key, label]) =>
        <Label key={key}>{label}<Input name={key} type="number" required={key === "views"} min={0}
          max={2147483647} step={1} placeholder={key === "views" ? undefined : "平台未提供可留空"}/></Label>)}</div>
      <Label>核对依据<Input name="evidence" required maxLength={1000} placeholder="例如视频号助手中的作品数据页或导出记录名称"/></Label>
      <Button disabled={save.isPending}>登记读数</Button><QueryError error={save.error}/>
      {save.isSuccess && <p role="status">读数已保存</p>}
    </form>
  </details>{report.observed_metrics?.map(row => <div key={row.id} className="border-l-2 pl-3">
    <p>{new Date(row.collected_at+"Z").toLocaleString()} · {row.source === "dashboard" ? "人工后台读数" : "手动调用采集器"}
      {row.period === "daily_refresh" && " · 平台隔日刷新"} · {row.post_id || report.post_id}</p>
    <p>{Object.entries(fields).map(([key, label]) => label+" "+(row[key as keyof typeof fields] ?? "未提供")).join(" · ")}</p>
    {row.evidence && <p>{row.evidence}</p>}
  </div>)}</div>
}
