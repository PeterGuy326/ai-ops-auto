import { Link } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { post, request } from "@/lib/api"
import type { WritingSettings } from "@/lib/project-writing"
import { QueryError } from "@/components/query-error"
import { Button } from "@/components/ui/button"

type Verdict = { conforms: boolean; column: string | null; reason: string; suggestion: string }
type Item = { id: number; title: string; updated_at: string; reviewable: boolean; verdict: Verdict | null; stale: boolean }
type Report = { configured: boolean; settings: WritingSettings; items: Item[] }

export function NewsReviewResult({ topicId, articleId }: { topicId:number; articleId:number }) {
  const data = useQuery({queryKey:["project-review",topicId],queryFn:()=>request<Report>(`/topics/${topicId}/writing-review`)})
  const item = data.data?.items.find(row=>row.id===articleId)
  const verdict = item?.verdict
  return <div className="space-y-1 text-sm">
    <Link className="underline" to={`/line?topic=${topicId}`}>内容路线审核</Link>
    {item && <p>{item.stale ? "规则或稿件已修改，待重审" : verdict ? verdict.conforms ? "符合路线" : "需要调整" : "待审核"}</p>}
    {verdict && !item?.stale && <><p>{verdict.reason}</p>{verdict.suggestion && <p>{verdict.suggestion}</p>}</>}
    <QueryError error={data.error}/>
  </div>
}

export function ProjectWritingReview({ topicId }: { topicId: number }) {
  const cache = useQueryClient()
  const key = ["project-review",topicId]
  const path = `/topics/${topicId}/writing-review`
  const data = useQuery({ queryKey:key,queryFn:()=>request<Report>(path) })
  const review = useMutation({mutationFn:(item:Item)=>post<Verdict>(path+"/"+item.id,{updated_at:item.updated_at}),
    onSettled:()=>cache.invalidateQueries({queryKey:key})})
  const report = data.data
  return <section className="mx-auto max-w-4xl space-y-4">
    <header className="page-heading"><h1>项目内容路线</h1><Link className="btn" to={`/settings?topic=${topicId}`}>编辑写作要求</Link></header>
    <QueryError error={data.error}/>
    {report && <><section className="panel settings-section"><h2>审核依据</h2>
      {report.configured ? <dl className="space-y-2">
        {report.settings.audience && <div><dt>目标读者</dt><dd>{report.settings.audience}</dd></div>}
        {!!report.settings.columns.length && <div><dt>栏目</dt><dd>{report.settings.columns.join("、")}</dd></div>}
        {report.settings.instructions && <div><dt>写作要求</dt><dd className="whitespace-pre-wrap">{report.settings.instructions}</dd></div>}
      </dl> : <p>请先在项目设置中填写审核依据。</p>}</section>
      <section className="panel settings-section"><h2>本项目草稿</h2>
        <Link className="link-button" to="/line?topic=all">查看共用内容路线</Link>
        {report.items.length===0 && <p>本项目暂无可审核的草稿。</p>}
        {report.items.map(item=><div className="space-y-2 border-b py-3" key={item.id}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Link className="underline" to={`/articles/${item.id}?topic=${topicId}`}>{item.title}</Link>
            <Button variant="outline" disabled={!item.reviewable || review.isPending} onClick={()=>review.mutate(item)}>
              {review.isPending && review.variables?.id===item.id ? "审核中…" : "按项目路线审核"}</Button></div>
          {item.verdict && <><p>{item.stale ? "规则或稿件已修改，待重审" : item.verdict.conforms ? "符合项目路线" : "需要调整"}
            {item.verdict.column && " · "+item.verdict.column}</p>
            <p>{item.verdict.reason}</p>{item.verdict.suggestion && <p>{item.verdict.suggestion}</p>}</>}
          {review.variables?.id===item.id && <QueryError error={review.error}/>}
        </div>)}
      </section></>}
  </section>
}
