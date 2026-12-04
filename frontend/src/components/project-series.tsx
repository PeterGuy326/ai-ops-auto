import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api, type Article } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"

export function ProjectSeries({ topicId }: { topicId: number }) {
  const stats = useQuery({queryKey:["series",topicId],queryFn:()=>api.series(topicId)})
  return <section className="panel settings-section">
    <div className="panel-heading"><h2>内容系列</h2></div>
    <QueryError error={stats.error}/>
    {stats.data && <div className="overflow-x-auto"><table className="w-full text-sm">
      <thead><tr className="border-b text-muted-foreground">
        {["系列","已发","草稿","实际 / 目标","距目标"].map(label=><th className="whitespace-nowrap p-2 text-left" key={label}>{label}</th>)}
      </tr></thead>
      <tbody>{stats.data.series.map(row=><tr className="border-b last:border-none" key={row.id}>
        <th scope="row" className="p-2 text-left font-medium">{row.name}</th>
        <td className="p-2">{row.published}</td><td className="p-2">{row.drafts}</td>
        <td className="whitespace-nowrap p-2">{row.actual}% / {row.target}%</td>
        <td className="whitespace-nowrap p-2">{row.gap > 0 ? "+" : ""}{row.gap} 个百分点</td>
      </tr>)}</tbody>
    </table></div>}
  </section>
}

export function SeriesEditor({ article }: { article: Article }) {
  const cache = useQueryClient()
  const stats = useQuery({queryKey:["series",article.topic_id],queryFn:()=>api.series(article.topic_id)})
  const [edits,setEdits] = useState<string[] | null>(null)
  const tags = edits ?? article.extra?.series ?? []
  const save = useMutation({mutationFn:()=>api.saveSeries(article.topic_id,article.id,tags),
    onSuccess:async()=>{
      await Promise.all([cache.invalidateQueries({queryKey:["articles"]}),cache.invalidateQueries({queryKey:["article",article.id]}),
        cache.invalidateQueries({queryKey:["series",article.topic_id]}),cache.invalidateQueries({queryKey:["news-desk",article.topic_id]})])
      setEdits(null)
    }})
  return <details className="space-y-2">
    <summary className="cursor-pointer text-sm font-medium">编辑系列标签</summary>
    <fieldset disabled={save.isPending} className="flex flex-wrap gap-3 text-sm">
      <legend className="sr-only">内容系列（可多选）</legend>
      {stats.data?.series.map(row=><label key={row.id} className="flex items-center gap-1.5">
        <input type="checkbox" checked={tags.includes(row.id)}
          onChange={e=>setEdits(e.target.checked ? [...tags,row.id] : tags.filter(tag=>tag!==row.id))}/>{row.name}
      </label>)}
    </fieldset>
    <Button variant="outline" size="sm" disabled={edits===null || save.isPending} onClick={()=>save.mutate()}>保存系列</Button>
    <QueryError error={stats.error || save.error}/>
  </details>
}
