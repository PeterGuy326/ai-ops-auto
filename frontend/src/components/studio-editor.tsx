import { useState } from "react"
import { Link } from "react-router-dom"
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query"
import { api, type ArticleDetail } from "@/lib/api"
import { hasCover } from "@/lib/article-labels"
import { ArticleCover } from "@/components/article-cover"
import { ManuscriptWorkbench } from "@/components/manuscript-workbench"
import { ManuscriptReferencesPanel } from "@/components/manuscript-references"
import { QueryError } from "@/components/query-error"

export function StudioEditor({article}:{article:ArticleDetail}) {
  const client = useQueryClient()
  const topics = useQuery({queryKey:["topics"],queryFn:api.topics})
  const state = useQuery({queryKey:["editorial",article.id],queryFn:()=>api.editorial(article.id)})
  const [tab,setTab] = useState("body")
  const [changes,edit] = useState<Pick<ArticleDetail,"title"|"body"|"updated_at"> | null>(null)
  const value = changes ?? article
  const dirty = !!changes && (changes.title!==article.title || changes.body!==article.body)
  const save = useMutation({mutationFn:()=>api.saveDraft(article.id,{title:value.title,body:value.body,updated_at:value.updated_at}),
    onSuccess:updated=>{
      client.setQueryData(["article",article.id],updated)
      for(const queryKey of [["articles"],["edition-approvals",article.id],["editorial",article.id],["project-plans",article.topic_id]]) void client.invalidateQueries({queryKey})
      edit(null)
    }})
  const editorial = state.data
  const original = editorial?.proposal?.source ?? (editorial?.final ? editorial.revisions?.[editorial.final]?.source : undefined)
  const suffix = "?topic="+article.topic_id
  return <><div className="page-heading"><div><h1>稿件编辑</h1><p className="subtitle">{topics.data?.find(t=>t.id===article.topic_id)?.name} · {editorial?.parent ? "平台稿" : "母稿"}{dirty ? " · 有未保存的修改" : ""}</p></div>
    <div className="actions"><Link className="btn" to={"/articles/"+article.id+suffix+"&view=detail"}>稿件详情</Link><button className="btn primary editor-save" disabled={!dirty || !value.title.trim() || save.isPending} onClick={()=>save.mutate()}>{save.isPending?"正在保存…":"保存草稿"}</button></div></div>
    <ManuscriptReferencesPanel article={article} editable={!dirty && !save.isPending}/>
    <div className="editing-grid"><section className="panel"><div className="editor-tabs">{[["body","正文"],["compare","对照原稿"]].map(([id,name])=><button className="tab" key={id} aria-pressed={tab===id} onClick={()=>setTab(id)}>{name}</button>)}</div>
      <div className="paper-pad">{tab==="body" ? <>
        <input className="text-title" aria-label="稿件标题" maxLength={256} disabled={save.isPending} value={value.title} onChange={e=>edit({...value,title:e.target.value})}/>
        {hasCover(article) && <ArticleCover id={article.id} version={article.updated_at} title={article.title} priority className="article-banner"/>}
        <textarea className="body-input" aria-label="稿件正文" disabled={save.isPending} value={value.body} onChange={e=>edit({...value,body:e.target.value})}/>
      </> : <><h2>{value.title}</h2><h3 className="small-heading">{original ? "留存原稿" : "当前已保存稿"}</h3><div className="compare-block">{original?.body ?? article.body}</div>
        <h3 className="small-heading">{editorial?.proposal ? "文风建议稿" : "编辑中的正文"}</h3><div className="compare-block suggestion">{editorial?.proposal?.body ?? value.body}</div></>}
        {dirty && <button className="link-button" disabled={save.isPending} onClick={()=>edit(null)}>撤销未保存的修改</button>}
        {save.isSuccess && !dirty && <p role="status" className="meta">草稿已保存</p>}<QueryError error={save.error || state.error}/>
      </div></section><aside className="studio-inspector"><fieldset disabled={dirty || save.isPending}>
        <ManuscriptWorkbench article={article}/></fieldset>{dirty && <p className="meta mt-2">保存本次修改后可继续处理稿件。</p>}</aside></div></>
}
