import { useSearchParams } from "react-router-dom"
import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { JobEvidencePanel, evidenceLabels } from "@/components/job-evidence"
import { api } from "@/lib/api"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Play, RefreshCw } from "lucide-react"
import { CategoryBadge } from "@/components/topics/category-badge"
import { QueryError } from "@/components/query-error"

const jobStatus: Record<string,string> = {pending:"待执行",running:"执行中",retrying:"等待重试",failed:"失败",dead:"已终止",success:"已执行"}
const STATUS_VARIANT: Record<string, "default" | "secondary" | "outline" | "destructive"> = {
  pending: "outline",
  running: "secondary",
  retrying: "secondary",
  success: "default",
  failed: "destructive",
  dead: "destructive",
}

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

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-bold">发布记录</h1>
        {currentTopic && (
          <p className="text-muted-foreground text-sm">
            当前过滤：{currentTopic.name}{" "}
            <CategoryBadge category={currentTopic.category} className="ml-1" />
          </p>
        )}
      </div>
      <label className="flex items-center gap-2">按账号查看 <select className="rounded border bg-background p-2" value={account} onChange={e=>{setAccount(e.target.value);setDetail(null)}}>
        <option value="">全部账号</option>{accounts.data?.map(a=><option value={a.id} key={a.id}>{accountName(a.id)}</option>)}</select></label>
      {exports.data?.filter(r=>!account || r.account_id===Number(account)).map(r=><div key={r.id} className="rounded border p-3">
        本地导出 · {r.title} · {accountName(r.account_id)} · {new Date(r.created_at+"Z").toLocaleString()} · 稿件版本 {r.version}</div>)}
      <Card>
        <CardHeader>
          <CardTitle>发布任务（{visible?.length ?? 0}）</CardTitle>
        </CardHeader>
        <CardContent>
          <QueryError error={error ?? exports.error ?? accounts.error ?? runMut.error ?? collectMut.error} />
          {error ? null : isLoading ? (
            <p className="text-sm text-muted-foreground">加载中...</p>
          ) : visible && visible.length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>任务与作品</TableHead>
                  <TableHead>平台</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead className="text-right">尝试</TableHead>
                  <TableHead>开始</TableHead>
                  <TableHead>结果链接</TableHead>
                  <TableHead>操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {visible.map((j) => (
                  <TableRow key={j.id}>
                    <TableCell className="font-mono text-xs">#{j.id} · {j.title}<div>{accountName(j.account_id)} · {j.backfill ? "历史回填" : "系统任务"}</div></TableCell>
                    <TableCell>
                      <Badge variant="outline">{j.platform}</Badge>
                    </TableCell>
                    <TableCell>
                      <Badge variant={j.visibility === "draft" ? "secondary" : STATUS_VARIANT[j.status] ?? "outline"}>
                        {evidenceLabels[j.visibility] && j.visibility !== "unconfirmed" ? evidenceLabels[j.visibility] : (jobStatus[j.status] || j.status)}{j.needs_review && " · 待人工核对"}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{j.attempts}</TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {j.started_at
                        ? new Date(j.started_at+"Z").toLocaleString("zh-CN")
                        : "—"}
                    </TableCell>
                    <TableCell className="max-w-xs truncate">
                      {j.platform_url ? (
                        <a
                          href={j.platform_url}
                          target="_blank"
                          rel="noopener"
                          className="text-primary underline-offset-4 hover:underline"
                        >
                          {j.platform_url}
                        </a>
                      ) : (
                        "—"
                      )}
                    </TableCell>
                    <TableCell>
                      <div className="flex gap-1">
                        <Button variant="outline" size="sm" onClick={() => setDetail(j.id)}>核对与复盘</Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => runMut.mutate(j.id)}
                          aria-label={"运行任务 "+j.id} disabled={runMut.isPending || !["pending","retrying"].includes(j.status)}
                        >
                          <Play className="size-3" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => collectMut.mutate(j.id)}
                          aria-label={"采集指标 "+j.id} disabled={collectMut.isPending}
                        >
                          <RefreshCw className="size-3" />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <p className="text-sm text-muted-foreground">还没有任务。</p>
          )}
        </CardContent>
      </Card>
      {selectedJob && <JobEvidencePanel key={selectedJob.id} id={selectedJob.id} revision={[selectedJob.status, selectedJob.attempts, selectedJob.finished_at, selectedJob.visibility].join("/")}/>}
    </div>
  )
}
