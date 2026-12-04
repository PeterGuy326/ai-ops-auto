import { useState } from "react"
import { Link } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { QueryError } from "@/components/query-error"
import { ReferencePicker } from "@/components/reference-picker"
import { post, request } from "@/lib/api"

type Option = {
  question: string; opening: string; missing: string[]
  references: {id: number; title: string; excerpt: string}[]
}
type Plan = {revision: string | null; article_id: number | null; options: Option[]}

export function CandidateAngles({ topicId, candidateId }: { topicId: number; candidateId: string }) {
  const [open, setOpen] = useState(false)
  return <details onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-medium">先挑角度再出稿</summary>
    {open && <AngleEditor key={topicId+":"+candidateId} topicId={topicId} candidateId={candidateId}/>}
  </details>
}

function AngleEditor({ topicId, candidateId }: { topicId: number; candidateId: string }) {
  const cache = useQueryClient()
  const key = ["candidate-angles", topicId, candidateId]
  const path = "/news/candidates/"+encodeURIComponent(candidateId)+"/angles"
  const scope = "?topic_id="+topicId
  const plan = useQuery({queryKey:key,queryFn:()=>request<Plan>(path+scope)})
  const suggest = useMutation({mutationFn:()=>post<Plan>(path+scope,{}),onSuccess:data=>cache.setQueryData(key,data)})
  const [index, setIndex] = useState(0)
  const [edits, setEdits] = useState<{question:string;opening:string}|null>(null)
  const [referenceIds, setReferenceIds] = useState<number[]>([])
  const current = plan.data?.options[index]
  const chosen = edits ?? current
  const draft = useMutation({mutationFn:()=>post<Plan>(path+"/draft"+scope,{
    revision:plan.data?.revision,index,question:chosen?.question,opening:chosen?.opening,reference_ids:referenceIds,
  }),onSuccess:async data=>{
    cache.setQueryData(key,data)
    await Promise.all([cache.invalidateQueries({queryKey:["articles"]}),
      cache.invalidateQueries({queryKey:["news-desk",topicId]}),cache.invalidateQueries({queryKey:["series",topicId]})])
  }})
  return <div className="mt-3 space-y-3 text-sm">
    <QueryError error={plan.error || suggest.error || draft.error}/>
    {plan.isPending && <p>正在读取切入点…</p>}
    {plan.data?.article_id ? <Link className="underline" to={`/articles/${plan.data.article_id}?topic=${topicId}`}>打开已生成的母稿</Link>
    : plan.data?.options.length ? <>
      <fieldset className="space-y-3" disabled={draft.isPending}><legend>选择读者问题</legend>
        {plan.data.options.map((opt,i)=><div key={opt.question} className="rounded border p-3">
          <label className="flex items-start gap-2 font-medium"><input type="radio" name={"angle-"+candidateId}
            checked={i===index} onChange={()=>{setIndex(i);setEdits(null)}}/>{opt.question}</label>
          <p className="my-2 whitespace-pre-wrap">{opt.opening}</p>
          {opt.references.length ? <ul>{opt.references.map(r=><li key={r.id}>
            <Link className="underline" to={`/articles/${r.id}?topic=${topicId}`}>{r.title}</Link>
            <p className="line-clamp-3 text-muted-foreground">{r.excerpt}</p></li>)}</ul> : <p className="text-muted-foreground">暂无匹配的项目旧稿</p>}
          {!!opt.missing.length && <p>待补材料 · {opt.missing.join("、")}</p>}
        </div>)}
        {chosen && <><label className="grid gap-1">本稿的读者问题<Input value={chosen.question} maxLength={500}
          onChange={e=>setEdits({question:e.target.value,opening:chosen.opening})}/></label>
          <label className="grid gap-1">本稿开头<Textarea rows={3} maxLength={3000} value={chosen.opening}
          onChange={e=>setEdits({question:chosen.question,opening:e.target.value})}/></label></>}
        <ReferencePicker ids={referenceIds} change={setReferenceIds} capturedOnly/>
      </fieldset>
      <Button disabled={draft.isPending || !chosen?.question.trim() || !chosen?.opening.trim()} onClick={()=>draft.mutate()}>
        {draft.isPending ? "正在写母稿…" : "按选定角度生成母稿"}</Button>
    </> : plan.isSuccess && <Button variant="outline" disabled={suggest.isPending} onClick={()=>suggest.mutate()}>
      {suggest.isPending ? "正在拟定…" : "拟定切入点"}</Button>}
    {(suggest.error || draft.error) && <Button variant="outline" onClick={()=>{setEdits(null);setIndex(0);draft.reset();suggest.reset();void plan.refetch()}}>重新读取选题</Button>}
  </div>
}
