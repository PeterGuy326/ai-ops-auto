import { FieldSelect, SelectItem } from "@/components/ui/select"
import { Plus, SlidersHorizontal } from "lucide-react"
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { useState } from "react"
import { useNavigate } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api, post, type Article, type Topic, type VoiceSource, type WritingVoice } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Label } from "@/components/ui/label"
import { QueryError } from "@/components/query-error"
import { VoiceStudio } from "@/components/voice-studio"
import { ReferencePicker } from "@/components/reference-picker"

async function readFile(file: File) {
  try { return new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()) }
  catch { throw new Error(file.name + " 无法读取，请选择 UTF-8 编码的全文文本。") }
}

function VoiceForm({ articles, voices, topicId }: { topicId: number; articles: Article[]; voices: WritingVoice[] }) {
  const client = useQueryClient()
  const [files, setFiles] = useState<File[]>([])
  const [archiveIds, setArchiveIds] = useState<number[]>([])
  const [name, setName] = useState("")
  const [rules, setRules] = useState("")
  const [sources, setSources] = useState<VoiceSource[]>([])
  const [savedVersion, setSavedVersion] = useState("")
  const [inputKey, setInputKey] = useState(0)
  const count = files.length + archiveIds.length
  const analyze = useMutation({
    mutationFn: async () => api.analyzeVoice(await Promise.all(files.map(async file =>
      ({ name: file.name, body: await readFile(file) }))), archiveIds, topicId),
    onSuccess: data => { setRules(data.rules); setSources(data.sources); setSavedVersion("") },
  })
  const save = useMutation({
    mutationFn: () => api.saveVoice({ name, rules, sources }, topicId),
    onSuccess: async voice => { setSavedVersion(voice.version); await client.invalidateQueries({ queryKey: ["voices"] }) },
  })
  const busy = analyze.isPending || save.isPending
  const archives = articles.filter(a => a.extra?.platform_archive)
  function resetSources() { setRules(""); setSources([]); setSavedVersion("") }
  function loadVoice(version: string) {
    const voice = voices.find(v => v.version === version)
    setName(voice?.name ?? ""); setRules(voice?.rules ?? ""); setSources(voice?.sources ?? [])
    setFiles([]); setArchiveIds([]); setInputKey(key => key + 1); setSavedVersion("")
  }
  return <fieldset disabled={busy} className="space-y-3">
    <Label htmlFor="voice-version">已有文风</Label>
    <FieldSelect id="voice-version" defaultValue="new" onValueChange={v => loadVoice(v === "new" ? "" : v)}>
      <SelectItem value="new">从代表作建立新档案</SelectItem>
      {voices.map(v => <SelectItem key={v.version} value={v.version}>{v.name} · {v.version.slice(0, 8)}</SelectItem>)}
    </FieldSelect>
    <Label htmlFor="voice-files">代表作全文（共 3～5 篇，支持 Markdown 和 TXT）</Label>
    <Input key={inputKey} id="voice-files" type="file" multiple accept=".md,.txt,.markdown" onChange={e => {
      setFiles(Array.from(e.target.files ?? [])); resetSources()
    }}/>
    {archives.length > 0 && <details><summary className="cursor-pointer text-sm">从历史归档选择（请先在详情页补录全文）</summary>
      <div className="max-h-48 overflow-auto p-2">{archives.map(a => <label key={a.id} className="flex gap-2 py-1 text-sm">
        <input type="checkbox" checked={archiveIds.includes(a.id)} onChange={e => {
          setArchiveIds(e.target.checked ? [...archiveIds, a.id] : archiveIds.filter(id => id !== a.id)); resetSources()
        }}/>{a.title}</label>)}</div></details>}
    <Button variant="outline" disabled={busy || count < 3 || count > 5} onClick={() => analyze.mutate()}>
      {analyze.isPending ? "正在分析全文…" : "分析代表作"}{count > 0 && "（" + count + " 篇）"}
    </Button>
    {sources.length > 0 && <>
      <p className="text-xs text-muted-foreground">来源 · {sources.map(s => s.file).join("、")}</p>
      <Label htmlFor="voice-name">文风名称</Label><Input id="voice-name" maxLength={128} value={name} onChange={e => setName(e.target.value)}/>
      <Label htmlFor="voice-rules">写作规则</Label><Textarea id="voice-rules" rows={8} value={rules} onChange={e => setRules(e.target.value)}/>
      <Button disabled={busy || !name.trim() || !rules.trim()} onClick={() => save.mutate()}>保存文风版本</Button>
    </>}
    <QueryError error={analyze.error || save.error}/>
    {savedVersion && <p role="status">已保存版本 {savedVersion.slice(0, 8)}</p>}
  </fieldset>
}

export function ManuscriptForm({ topics, topicId, firstDraft = false }: { topics: Topic[]; topicId?: number | null; firstDraft?: boolean }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const [topic, setTopic] = useState(String(topicId ?? topics[0]?.id ?? ""))
  const [title, setTitle] = useState("")
  const [body, setBody] = useState("")
  const [material, setMaterial] = useState("")
  const [referenceIds, setReferenceIds] = useState<number[]>([])
  const [referenceReceipt, setReferenceReceipt] = useState("")
  const preview = useMutation({
    mutationFn: () => post<{title: string; body: string; reference_receipt?: string}>(
      `/topics/${topic}/draft-preview`, {material, reference_ids: referenceIds},
    ),
    onSuccess: draft => {
      setTitle(draft.title); setBody(draft.body); setReferenceReceipt(draft.reference_receipt ?? "")
    },
  })
  const save = useMutation({
    mutationFn: () => {
      if (firstDraft) return post<Article>("/articles/first-draft", { title, body })
      if (referenceReceipt) return post<Pick<Article, "id" | "topic_id">>(
        `/topics/${topic}/reference-drafts`, {title, body, reference_ids: referenceIds, reference_receipt: referenceReceipt},
      )
      return api.createManuscript(Number(topic), title.trim(), body)
    },
    onSuccess: async a => {
      await Promise.all([client.invalidateQueries({ queryKey: ["articles"] }), client.invalidateQueries({ queryKey: ["topics"] })])
      navigate("/articles/" + a.id + "?topic=" + a.topic_id)
    },
  })
  return <form className="space-y-3" onSubmit={e => { e.preventDefault(); save.mutate() }}>
    {firstDraft ? <p className="text-sm text-muted-foreground">稿件将保存到「我的创作」。</p> : <><Label htmlFor="manuscript-topic">所属专题</Label>
    <FieldSelect id="manuscript-topic" disabled={preview.isPending || !!referenceReceipt || save.isPending}
      required value={topic} placeholder="选择专题" onValueChange={value => {setTopic(value); setReferenceIds([])}}>
      {topics.filter(t => !topicId || t.id === topicId).map(t => <SelectItem key={t.id} value={String(t.id)}>{t.name}</SelectItem>)}
    </FieldSelect></>}
    {!firstDraft && topic && !title && !body && <details className="space-y-2">
      <summary className="cursor-pointer font-medium">从素材生成草稿</summary>
      <Label htmlFor="draft-material">素材与写作要求</Label>
      <Textarea id="draft-material" rows={4} maxLength={80000} value={material} disabled={preview.isPending}
        onChange={e=>setMaterial(e.target.value)}/>
      <fieldset disabled={preview.isPending}><ReferencePicker ids={referenceIds} change={setReferenceIds} capturedOnly/></fieldset>
      <Button type="button" variant="outline" disabled={!material.trim() || preview.isPending}
        onClick={()=>preview.mutate()}>{preview.isPending ? "正在写稿…" : "生成草稿"}</Button>
      <QueryError error={preview.error}/>
    </details>}
    <Label htmlFor="manuscript-title">原稿标题</Label><Input id="manuscript-title" disabled={preview.isPending} required maxLength={256} value={title} onChange={e => setTitle(e.target.value)}/>
    <Label htmlFor="manuscript-body">原稿全文</Label><Textarea id="manuscript-body" disabled={preview.isPending} required rows={8} value={body} onChange={e => setBody(e.target.value)}/>
    {referenceReceipt && <div className="flex flex-wrap items-center gap-2 text-sm">
      <span>本次出稿使用 {referenceIds.length} 篇参考</span>
      <Button type="button" size="sm" variant="ghost" disabled={save.isPending} onClick={() => {
        setTitle(""); setBody(""); setReferenceReceipt(""); save.reset()
      }}>返回素材重选</Button>
    </div>}
    <Button disabled={(!topic && !firstDraft) || !title.trim() || !body.trim() || save.isPending}>保存原稿</Button>
    <QueryError error={save.error}/>
  </form>
}

export function NewManuscript({ topics, topicId }: { topics: Topic[]; topicId: number | null }) {
  return <Dialog>
    <DialogTrigger asChild><Button><Plus/>新建稿件</Button></DialogTrigger>
    <DialogContent className="studio-dialog" aria-describedby={undefined}>
      <DialogTitle>新建稿件</DialogTitle>
      <ManuscriptForm topics={topics} topicId={topicId}/>
    </DialogContent>
  </Dialog>
}

export function VoiceLibrary({ articles, topicId }: { articles?: Article[]; topicId: number | null }) {
  const [open, setOpen] = useState(false)
  const samples = useQuery({
    queryKey: ["articles", {topic_id: topicId}],
    queryFn: () => api.articles(topicId),
    enabled: open && !!topicId && articles === undefined,
  })
  const voices = useQuery({
    queryKey: ["voices", topicId],
    queryFn: () => api.voices(topicId!),
    enabled: open && !!topicId,
  })
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild><Button variant="outline" disabled={!topicId}><SlidersHorizontal/>个人文风档案</Button></DialogTrigger>
    <DialogContent className="studio-dialog sm:max-w-3xl" aria-describedby={undefined}>
      <DialogTitle>个人文风档案</DialogTitle>
      <QueryError error={voices.error || samples.error}/>
      {topicId && <div key={topicId} className="space-y-4"><VoiceStudio topic={topicId} voices={voices.data ?? []}/>
        <details className="border-t pt-3"><summary className="cursor-pointer text-sm font-medium">使用全文统计或历史归档建立文风</summary>
          <div className="pt-3"><VoiceForm topicId={topicId} articles={articles ?? samples.data ?? []} voices={voices.data ?? []}/></div></details></div>}
    </DialogContent>
  </Dialog>
}
