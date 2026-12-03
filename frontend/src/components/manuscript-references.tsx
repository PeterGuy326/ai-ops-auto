import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"
import { ReferencePicker } from "@/components/reference-picker"
import { request, type ArticleDetail } from "@/lib/api"
import { referenceStatus, safeSource, type ManuscriptReferences, type Outline, type PinnedReference } from "@/lib/references"

function Summary({ label, outline }: { label: string; outline: Outline }) {
  return <div className="min-w-0 space-y-2 rounded-md border p-3">
    <h4 className="break-words font-medium">{label}</h4>
    <dl className="space-y-2 text-sm">
      <div><dt className="font-medium">结构</dt>
        {outline.headings.length ? <dd><ol className="space-y-0.5">
          {outline.headings.map((heading, i) => <li className="break-words" key={i} style={{paddingInlineStart: (heading.level - 1) * 8}}>
            H{heading.level} · {heading.text}</li>)}
        </ol></dd> : <dd>无分节标题</dd>}
      </div>
      <div><dt className="font-medium">开头 · {outline.opening_style}</dt>
        {outline.opening && <dd className="break-words">{outline.opening}</dd>}</div>
      <div><dt className="font-medium">段落</dt>
        <dd>{outline.paragraph_lengths.length} 段
          {outline.paragraph_lengths.length > 0 && " · 字数 " + outline.paragraph_lengths.join("、")}</dd></div>
      <div><dt className="font-medium">配图</dt><dd>正文 {outline.inline_image_count} 张
        {outline.image_positions.length > 0 && " · " + outline.image_positions.map(position =>
          position === 0 ? "开头前" : `第 ${position} 段后`).join("、")}
        {outline.unplaced_image_count > 0 && ` · ${outline.unplaced_image_count} 张位置未记录`}
        {outline.has_cover && " · 有封面"}</dd></div>
    </dl>
  </div>
}

function Comparison({ reference, article, input }: { reference: PinnedReference; article: Outline; input: boolean }) {
  const source = safeSource(reference.url)
  return <details className="rounded-md border px-3 py-2">
    <summary className="cursor-pointer break-words text-sm font-medium">
      {reference.title} · {input ? "出稿输入" : "版本对比"}
    </summary>
    <div className="mt-2 space-y-2 text-sm">
      <p className="flex flex-wrap gap-2 text-muted-foreground">
        {reference.platform} · {reference.author && reference.author + " · "}
        {reference.channel === "feishu" ? "飞书" : reference.channel} · {reference.received_at}
        {" · 快照 " + reference.version.slice(0, 8)}
        {source && <a className="underline" href={source} target="_blank" rel="noreferrer">原链接</a>}
      </p>
      {reference.status === "captured"
        ? <div className="grid gap-2 sm:grid-cols-2"><Summary label="我的稿" outline={article}/>
            <Summary label="参考稿" outline={reference.structure}/></div>
        : <p>{referenceStatus[reference.status]}。已有快照后可重新关联并对比。</p>}
    </div>
  </details>
}

function ComparePanel({ article, editable }: { article: ArticleDetail; editable: boolean }) {
  const client = useQueryClient()
  const key = ["article-references", article.topic_id, article.id, article.updated_at]
  const path = `/topics/${article.topic_id}/articles/${article.id}/references`
  const result = useQuery({queryKey: key, queryFn: () => request<ManuscriptReferences>(path)})
  const [draft, setDraft] = useState<number[] | null>(null)
  const [history, setHistory] = useState("")
  const current = result.data?.current
  const stored = result.data?.versions.find(item => item.version === (history || current?.version))
  const selected = draft ?? stored?.selected.map(item => item.id) ?? []
  const save = useMutation({
    mutationFn: () => request<ManuscriptReferences>(path, {
      method: "PUT", body: JSON.stringify({updated_at: article.updated_at, reference_ids: selected}),
    }),
    onSuccess: async data => {
      client.setQueryData(key, data)
      setDraft(null)
      await Promise.all([
        client.invalidateQueries({queryKey: ["article", article.id]}),
        client.invalidateQueries({queryKey: ["editorial", article.id]}),
      ])
    },
  })
  return <div className="mt-3 space-y-3">
    <QueryError error={result.error || save.error}/>
    {result.isPending && <p role="status">正在读取版本…</p>}
    {current && <>
      <label className="flex flex-wrap items-center gap-2 text-sm">稿件版本
        <select className="rounded-md border bg-background px-2 py-1" value={history}
          onChange={e => {setHistory(e.target.value); setDraft(null)}}>
          <option value="">当前 · {current.version.slice(0, 8)}</option>
          {result.data?.versions.filter(item => item.version !== current.version).map(item =>
            <option key={item.version} value={item.version}>{item.title} · {item.version.slice(0, 8)}</option>)}
        </select>
      </label>
      {editable && !history && <fieldset disabled={save.isPending} className="space-y-2">
        <ReferencePicker ids={selected} change={setDraft}/>
        {draft !== null && <Button size="sm" type="button" onClick={() => save.mutate()}>关联到当前版本</Button>}
      </fieldset>}
      {stored?.inputs.map(ref => <Comparison key={"input-" + ref.id} reference={ref} article={stored.structure} input/>)}
      {stored?.selected.map(ref => <Comparison key={"selected-" + ref.id} reference={ref} article={stored.structure} input={false}/>)}
      {!stored?.inputs.length && !stored?.selected.length && <p className="text-sm text-muted-foreground">这个版本暂无关联参考。</p>}
    </>}
  </div>
}

export function ManuscriptReferencesPanel({ article, editable }: { article: ArticleDetail; editable: boolean }) {
  const [open, setOpen] = useState(false)
  return <details className="rounded-md border p-4" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-medium">参考与版本对比</summary>
    {open && <ComparePanel article={article} editable={editable}/>}
  </details>
}
