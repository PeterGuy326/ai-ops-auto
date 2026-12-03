import { useState } from "react"
import { Link } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Check, ChevronDown, FilePenLine, RefreshCw, X } from "lucide-react"
import { api, type EditorialVerdict } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { ProjectWritingReview } from "@/components/project-writing-review"

function VerdictBadge({ v, stale }: { v: EditorialVerdict | null; stale: boolean }) {
  if (!v || stale) return <span className="rounded-full border border-dashed px-2 py-0.5 text-xs text-muted-foreground">{v ? "路线已改，待重审" : "未审核"}</span>
  return v.conforms
    ? <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-xs text-emerald-400"><Check className="size-3"/>符合 · {v.column}</span>
    : <span className="inline-flex items-center gap-1 rounded-full bg-destructive/15 px-2 py-0.5 text-xs text-destructive"><X className="size-3"/>不通过</span>
}

export default function EditorialLine() {
  const {topicId} = useTopicFilter()
  return topicId ? <ProjectWritingReview key={topicId} topicId={topicId}/> : <LegacyEditorialLine/>
}

function LegacyEditorialLine() {
  const client = useQueryClient()
  const query = useQuery({ queryKey: ["editorial-line"], queryFn: api.editorialLine })
  const [draft, setDraft] = useState<string | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: () => api.saveEditorialLine(draft ?? ""),
    onSuccess: data => { client.setQueryData(["editorial-line"], data); setDraft(null); void client.invalidateQueries({ queryKey: ["articles"] }) },
  })
  const review = useMutation({
    mutationFn: api.reviewEditorialLine,
    onSuccess: () => { void client.invalidateQueries({ queryKey: ["editorial-line"] }); void client.invalidateQueries({ queryKey: ["articles"] }) },
  })
  const d = query.data
  const line = draft ?? d?.line ?? ""
  const editing = draft !== null
  const passed = d?.packages.filter(p => p.verdict && !p.stale && p.verdict.conforms).length ?? 0
  return <section className="mx-auto max-w-5xl space-y-6">
    <header className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">内容路线</h1>
        <p className="mt-1 text-sm text-muted-foreground">写什么、不写什么，以这份文件为准。选题 Bot 和主笔都读它；流水线出的稿不符合就不能发布。</p>
      </div>
      <Button onClick={() => review.mutate()} disabled={review.isPending || !d}>
        <RefreshCw className={review.isPending ? "animate-spin" : ""}/>{review.isPending ? "正在逐套审查…" : "按路线审查所有草稿"}
      </Button>
    </header>
    <QueryError error={query.error || save.error || review.error}/>
    {review.isSuccess && <p role="status" className="text-sm text-muted-foreground">
      审查完成：{review.data.reviewed.length} 套已判，其中 {review.data.reviewed.filter(v => v.conforms).length} 套符合；{review.data.failed.length} 套失败。
      {review.data.failed.map(f => <span key={f.package} className="ml-2 text-destructive">{f.package.slice(0, 10)}：{f.error}</span>)}
    </p>}
    {review.isPending && <p role="status" className="text-sm text-muted-foreground">每套稿由本机模型对照路线判断，约 15 秒一套，请稍候。</p>}

    {d && <>
      <section aria-label="审核结果" className="space-y-3">
        <div className="flex items-baseline gap-3"><h2 className="text-lg font-semibold">草稿审核</h2>
          <span className="text-sm text-muted-foreground">{d.packages.length} 套 · {passed} 套符合 · {d.packages.length - passed} 套不通过或未审</span></div>
        {!d.packages.length && <p className="text-sm text-muted-foreground">还没有流水线出的草稿。</p>}
        {d.packages.map(p => {
          const v = p.verdict
          const isOpen = open === p.package
          return <article key={p.package} className="rounded-xl border bg-card">
            <button type="button" onClick={() => setOpen(isOpen ? null : p.package)}
              className="flex w-full items-start gap-3 p-4 text-left focus-visible:ring-2 focus-visible:ring-ring">
              <ChevronDown className={`mt-0.5 size-4 shrink-0 transition-transform ${isOpen ? "" : "-rotate-90"}`}/>
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <VerdictBadge v={v} stale={p.stale}/>
                  <span className="font-medium">{p.title}</span>
                </div>
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
                  <span>{new Date(p.created_at).toLocaleDateString("zh-CN")}</span>
                  {p.article_ids.map(id => <Link key={id} className="underline underline-offset-2 hover:text-foreground" to={`/articles/${id}`}>#{id}</Link>)}
                </div>
                {v && !v.conforms && !p.stale && <p className="text-sm text-muted-foreground">{v.reason}</p>}
              </div>
            </button>
            {isOpen && v && <div className="space-y-3 border-t px-4 py-4 text-sm">
              <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-[auto_1fr]">
                <dt className="text-muted-foreground">归入栏目</dt><dd>{v.column}</dd>
                <dt className="text-muted-foreground">亲手实跑</dt><dd>{v.hands_on}</dd>
                <dt className="text-muted-foreground">怎么救回来</dt><dd className={v.fix ? "" : "text-muted-foreground"}>{v.fix ?? "—"}</dd>
                <dt className="text-muted-foreground">审核时间</dt><dd>{new Date(v.reviewed_at).toLocaleString("zh-CN", { hour12: false })}</dd>
              </dl>
              <div className="flex flex-wrap gap-2">
                {p.article_ids.map(id => <Button key={id} size="sm" variant="outline" asChild><Link to={`/articles/${id}`}>打开 #{id}</Link></Button>)}
              </div>
            </div>}
          </article>
        })}
      </section>

      <section aria-label="路线文件" className="space-y-3">
        <div className="flex items-center justify-between gap-3">
          <div><h2 className="text-lg font-semibold">路线文件</h2>
            <p className="text-xs text-muted-foreground">{d.line_file.replace(/^.*基建自动化\//, "")} · 版本 {d.line_hash}{editing && " · 有未保存的修改"}</p></div>
          {editing
            ? <div className="flex gap-2">
                <Button size="sm" onClick={() => save.mutate()} disabled={save.isPending || !draft.trim()}>{save.isPending ? "保存中…" : "保存"}</Button>
                <Button size="sm" variant="outline" onClick={() => setDraft(null)}>取消</Button>
              </div>
            : <Button size="sm" variant="outline" onClick={() => setDraft(d.line)}><FilePenLine/>修改路线</Button>}
        </div>
        {editing
          ? <textarea aria-label="路线内容" value={line} onChange={e => setDraft(e.target.value)}
              className="min-h-[480px] w-full rounded-lg border bg-background p-4 font-mono text-sm leading-6"/>
          : <pre className="max-h-[480px] overflow-auto whitespace-pre-wrap rounded-xl border bg-card p-4 text-sm leading-7">{line}</pre>}
        {editing && <p className="text-xs text-muted-foreground">保存后所有已有审核会标为「路线已改，待重审」，再点一次审查即可。</p>}
      </section>
    </>}
    {query.isPending && !d && <p>正在读取路线…</p>}
  </section>
}
