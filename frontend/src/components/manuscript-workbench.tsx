import { ArrowUpRight, Check, FileCheck2, ImagePlus, Layers, PenLine, Upload } from "lucide-react"
import { VoiceLibrary } from "@/components/writing-library"
import { MediaPackages, MediaSource } from "@/components/media-packages"
import "./manuscript-workbench.css"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { useState } from "react"
import { Link } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api, post, editionNames, type EditionPlatform, type ArticleDetail, type Editorial, type WritingVoice } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { QueryError } from "@/components/query-error"
import { EditionApproval } from "@/components/edition-approval"
import { profileQuery } from "@/lib/project-writing"

type WorkProps = { article: ArticleDetail; state: Editorial; update: (data: Editorial) => void }

function Proposal({ article, state, update }: WorkProps) {
  const p = state.proposal!
  const [title, setTitle] = useState(p.source.title)
  const [body, setBody] = useState(p.body)
  const save = useMutation({ mutationFn: () => api.finalize(article.id, state.updated_at, title, body), onSuccess: update })
  const dismiss = useMutation({
    mutationFn: () => post<Editorial>("/articles/"+article.id+"/editorial/dismiss-proposal", { updated_at: state.updated_at }),
    onSuccess: update,
  })
  if (p.source.body !== article.body || p.source.title !== article.title) return <div className="space-y-2">
    <p role="status">这份建议基于旧稿。可撤下旧建议或按当前正文重新润色。</p>
    <Button variant="outline" disabled={dismiss.isPending} onClick={() => dismiss.mutate()}>撤下旧建议</Button>
    <QueryError error={dismiss.error}/>
  </div>
  return <div className="space-y-3">
    <details open><summary className="cursor-pointer text-sm font-medium">{p.author ? "查看 Agent 修改建议" : "查看模型修改"}</summary>
      {p.diff.length ? <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded border p-3 text-sm">{p.diff.map((line, i) =>
        <span key={i} className={line.startsWith("+") ? "block bg-emerald-100 text-emerald-950" : line.startsWith("-") ? "block bg-rose-100 text-rose-950" : "block"}>{line}</span>)}</pre>
        : <p className="text-sm text-muted-foreground">模型保留了原文。</p>}</details>
    <details><summary className="cursor-pointer text-sm">原稿全文</summary><p className="whitespace-pre-wrap">{p.source.body}</p></details>
    <Label htmlFor="final-title">定稿标题</Label><Input id="final-title" maxLength={256} value={title} onChange={e => setTitle(e.target.value)}/>
    <Label htmlFor="final-body">定稿正文</Label><Textarea id="final-body" className="min-h-64" value={body} onChange={e => setBody(e.target.value)}/>
    <div className="flex flex-wrap gap-2">
      <Button disabled={save.isPending || dismiss.isPending || !title.trim() || !body.trim()} onClick={() => save.mutate()}>保存为定稿</Button>
      <Button variant="outline" disabled={save.isPending || dismiss.isPending} onClick={() => dismiss.mutate()}>保留原稿</Button>
    </div>
    <QueryError error={save.error || dismiss.error}/>
  </div>
}

function Master({ article, state, update, voices }: WorkProps & { voices: WritingVoice[] }) {
  const [chosenVoice, choose] = useState("")
  const settings = useQuery(profileQuery(article.topic_id))
  const voice = chosenVoice || state.proposal?.voice || settings.data?.settings.default_voice || voices[0]?.version || ""
  const profile = voices.find(v=>v.version===voice)
  const polish = useMutation({ mutationFn: () => api.polish(article.id, state.updated_at, voice), onSuccess: update })
  const manual = useMutation({ mutationFn: () => api.finalize(article.id, state.updated_at, article.title, article.body, voice || null), onSuccess: update })
  const [platforms, setPlatforms] = useState<EditionPlatform[]>(["wechat_mp"])
  const upload = useMutation({mutationFn: (file: File) => api.uploadImage(article.id, state.updated_at, file), onSuccess: update})
  const editions = useMutation({ mutationFn: () => api.editions(article.id, state.updated_at, platforms), onSuccess: update })
  const revision = state.final && state.revisions?.[state.final]
  const current = revision && revision.title === article.title && revision.body === article.body
  const ids = state.final ? state.editions?.[state.final] : undefined
  const busy = polish.isPending || editions.isPending || manual.isPending || upload.isPending
  const draft = article.status === "draft"
  const images = article.assets.filter(asset => asset.asset_type === "image")
  return <div className="master-tools">
    {(draft || profile) && <section className="master-section">
      <h3><PenLine/>项目文风</h3>
      {profile && <details className="master-details">
        <summary>{profile.name} · {profile.sources.length} 篇代表作</summary>
        <ul>{profile.sources.map((sample, i) => <li key={i}>{sample.file}</li>)}</ul>
        <h4>编辑规则</h4><p>{profile.rules}</p>
      </details>}
      {draft && (voices.length ? <>
        <Label htmlFor="polish-voice">文风版本</Label>
        <FieldSelect id="polish-voice" value={voice} onValueChange={choose}>
          {voices.map(v => <SelectItem key={v.version} value={v.version}>{v.name} · {v.version.slice(0, 8)}</SelectItem>)}
        </FieldSelect>
        <Button variant="outline" disabled={!article.body.trim() || busy || !!state.proposal && state.proposal.source.body === article.body && state.proposal.source.title === article.title && state.proposal.voice === voice}
          onClick={() => polish.mutate()}>{polish.isPending ? "正在润色…" : "按我的文风润色"}</Button>
      </> : <div className="master-voice-empty"><span>尚未设置文风</span><VoiceLibrary topicId={article.topic_id}/></div>)}
      <QueryError error={polish.error}/>
    </section>}
    {draft && <section className="master-section">
      <h3><ImagePlus/>母稿配图</h3>
      <label className="master-upload">
        <Upload aria-hidden="true"/>
        <span>{upload.isPending ? "正在上传…" : "添加图片"}<small>JPEG / PNG</small></span>
        <input type="file" aria-label="添加母稿配图" accept="image/jpeg,image/png" disabled={busy} onChange={e => {
          const file = e.target.files?.[0]
          if (file) upload.mutate(file)
          e.target.value = ""
        }}/>
      </label>
      {images.length > 0 && <details className="master-details">
        <summary>已添加 {images.length} 张图片</summary>
        <ul>{images.map(asset => <li key={asset.id}>{asset.meta?.name || asset.local_path.split(/[\\/]/).pop() || "图片 #" + asset.id}</li>)}</ul>
      </details>}
      {upload.isSuccess && <span className="master-hint" role="status">已添加配图</span>}
      <QueryError error={upload.error}/>
    </section>}
    <section className="master-section">
      <h3><FileCheck2/>母稿定稿</h3>
      {revision && <>
        <div className="master-version"><span>{current && <Check/>}{current ? "已保存定稿" : "正文已修改，需重新定稿"}</span><code>版本 {state.final?.slice(0, 8)}</code></div>
        <details className="master-details"><summary>查看留存原稿</summary><p>{revision.source.body}</p></details>
      </>}
      {state.proposal && draft && <Proposal key={state.updated_at} article={article} state={state} update={update}/>}
      {draft && !current && !state.proposal && <Button variant="outline" disabled={busy} onClick={() => manual.mutate()}>
        {manual.isPending ? "正在定稿…" : "按当前正文定稿"}</Button>}
      <QueryError error={manual.error}/>
    </section>
    {revision && (current || state.media_editions) && <MediaPackages article={article} state={state}
      canCreate={!!current && draft && !state.proposal}/>}
    {revision && <section className="master-section">
      <h3 id="edition-heading"><Layers/>平台稿</h3>
      {Object.entries(ids || {}).map(([key,id]) => <Link className="master-edition-link" key={key} to={"/articles/"+id+"?topic="+article.topic_id}>
        编辑{editionNames[key as EditionPlatform]}版<ArrowUpRight size={15}/></Link>)}
      {draft && <>
        <fieldset aria-labelledby="edition-heading" className="master-platforms">
          {(Object.keys(editionNames) as EditionPlatform[]).map(platform => <label key={platform}>
            <input type="checkbox" disabled={!!ids?.[platform] || busy} checked={!!ids?.[platform] || platforms.includes(platform)}
              onChange={e => setPlatforms(e.target.checked ? [...platforms, platform] : platforms.filter(item => item !== platform))}/>
            {editionNames[platform]}
          </label>)}
        </fieldset>
        <Button disabled={busy || !current || !!state.proposal || !platforms.some(k => !ids?.[k])} onClick={() => editions.mutate()}>
          {editions.isPending ? "正在生成…" : "生成所选平台稿"}</Button>
      </>}
      <QueryError error={editions.error}/>
    </section>}
  </div>
}

function ArchiveForm({ article, initial }: { article: ArticleDetail; initial: string }) {
  const client = useQueryClient()
  const [body, setBody] = useState(initial)
  const save = useMutation({ mutationFn: () => api.saveArchiveBody(article.id, article.updated_at, body),
    onSuccess: () => { void client.invalidateQueries({ queryKey: ["article", article.id] }); void client.invalidateQueries({ queryKey: ["editorial", article.id] }) } })
  return <details><summary className="cursor-pointer">历史归档全文</summary><div className="mt-3 space-y-2">
    <Label htmlFor="archive-body">代表作原文</Label><Textarea id="archive-body" rows={7} value={body} onChange={e => setBody(e.target.value)}/>
    <Button disabled={!body.trim() || save.isPending} onClick={() => save.mutate()}>保存归档全文</Button>
    {save.isSuccess && <p role="status">全文已保存</p>}<QueryError error={save.error}/></div></details>
}

function EditionSource({ article, state, update }: WorkProps) {
  const parent = state.parent!
  const master = useQuery({ queryKey: ["article", parent.id], queryFn: () => api.article(parent.id) })
  const [ids, setIds] = useState((state.images ?? []).map(item => item.source))
  const save = useMutation({ mutationFn: () => api.selectImages(article.id, state.updated_at, ids), onSuccess: update })
  const images = master.data?.assets.filter(asset => asset.asset_type === "image") ?? []
  return <div className="space-y-2 text-sm"><p><Link className="underline" to={"/articles/" + parent.id + "?topic=" + article.topic_id}>查看母稿 #{parent.id}</Link>
    {" · 定稿 " + parent.revision.slice(0, 8) + " · 文风 " + (parent.voice?.slice(0, 8) ?? "手动定稿")}</p>
    {images.length > 0 && article.status === "draft" && <fieldset className="space-y-1"><legend>本版配图</legend>
      <Label htmlFor="edition-cover">封面（排在素材包第一张）</Label>
      <FieldSelect id="edition-cover" value={String(ids[0] ?? "")} placeholder="选择封面" onValueChange={value => {
        const id = Number(value)
        setIds([id, ...ids.filter(item => item !== id)])
      }}>
        {images.map(a => <SelectItem key={a.id} value={String(a.id)}>{a.meta?.name || "图片 #"+a.id}</SelectItem>)}
      </FieldSelect>{images.map(a => <label key={a.id} className="flex gap-2">
      <input type="checkbox" checked={ids.includes(a.id)} onChange={e => setIds(e.target.checked ? [...ids, a.id] : ids.filter(i => i !== a.id))}/>
      {a.meta?.name || a.local_path.split(/[\\/]/).pop()}</label>)}<Button variant="outline" disabled={save.isPending} onClick={() => save.mutate()}>保存配图</Button></fieldset>}
    <QueryError error={master.error || save.error}/><EditionApproval article={article} issue={state.approval_issue}/></div>
}

export function ManuscriptWorkbench({ article, showMediaDownload = true }: {
  article: ArticleDetail; showMediaDownload?: boolean
}) {
  const client = useQueryClient()
  const state = useQuery({ queryKey: ["editorial", article.id], queryFn: () => api.editorial(article.id) })
  const archive = !!article.extra?.platform_archive
  const isText = ["long_article", "image_text"].includes(article.content_type)
  const voices = useQuery({ queryKey: ["voices", article.topic_id], queryFn: () => api.voices(article.topic_id), enabled: isText && !archive && article.status === "draft" && !!state.data && !state.data.parent })
  function update(data: Editorial) {
    client.setQueryData(["editorial", article.id], data)
    void client.invalidateQueries({ queryKey: ["article", article.id] })
    void client.invalidateQueries({ queryKey: ["articles"] })
  }
  if (state.data?.media_kind && state.data.parent)
    return <Card className="master-card"><MediaSource article={article} state={state.data} showDownload={showMediaDownload}/></Card>
  if (!isText || (!archive && article.status !== "draft" && !state.data?.parent && !state.data?.final)) return null
  if (!archive && state.data && !state.data.parent) return <Card className="master-card">
    <QueryError error={state.error || voices.error}/>
    {voices.isLoading ? <p className="master-section" role="status">正在读取项目文风…</p> :
      <Master article={article} state={state.data} update={update} voices={voices.data ?? []}/>}
  </Card>
  return <Card><CardHeader><CardTitle>{archive ? "归档正文" : state.data?.parent ? "平台稿来源" : "稿件设置"}</CardTitle></CardHeader>
    <CardContent><QueryError error={state.error}/>
      {state.data && (archive ? <ArchiveForm article={article} initial={state.data.archive_body ?? ""}/> :
        <EditionSource key={state.data.updated_at} article={article} state={state.data} update={update}/>)}
    </CardContent></Card>
}
