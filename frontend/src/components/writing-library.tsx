import { Plus, SlidersHorizontal } from "lucide-react"
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { useState } from "react"
import { useNavigate } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api, type Article, type Topic, type VoiceSource, type WritingVoice } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Label } from "@/components/ui/label"
import { QueryError } from "@/components/query-error"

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
    <select id="voice-version" defaultValue="" className="block w-full rounded-md border bg-background p-2" onChange={e => loadVoice(e.target.value)}>
      <option value="">从代表作建立新档案</option>
      {voices.map(v => <option key={v.version} value={v.version}>{v.name} · {v.version.slice(0, 8)}</option>)}
    </select>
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

export function ManuscriptForm({ topics, topicId }: { topics: Topic[]; topicId?: number | null }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const [topic, setTopic] = useState(String(topicId ?? topics[0]?.id ?? ""))
  const [title, setTitle] = useState("")
  const [body, setBody] = useState("")
  const save = useMutation({
    mutationFn: () => api.createManuscript(Number(topic), title.trim(), body),
    onSuccess: a => { void client.invalidateQueries({ queryKey: ["articles"] }); navigate("/articles/" + a.id + "?topic=" + a.topic_id) },
  })
  return <form className="space-y-3" onSubmit={e => { e.preventDefault(); save.mutate() }}>
    <Label htmlFor="manuscript-topic">所属专题</Label>
    <select className="block w-full rounded-md border bg-background p-2" id="manuscript-topic" required value={topic} onChange={e => setTopic(e.target.value)}>
      <option value="">选择专题</option>{topics.filter(t => !topicId || t.id === topicId).map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
    </select>
    <Label htmlFor="manuscript-title">原稿标题</Label><Input id="manuscript-title" required maxLength={256} value={title} onChange={e => setTitle(e.target.value)}/>
    <Label htmlFor="manuscript-body">原稿全文</Label><Textarea id="manuscript-body" required rows={8} value={body} onChange={e => setBody(e.target.value)}/>
    <Button disabled={!topic || !title.trim() || !body.trim() || save.isPending}>保存原稿</Button>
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

export function VoiceLibrary({ articles, topicId }: { articles: Article[]; topicId: number | null }) {
  const [open, setOpen] = useState(false)
  const voices = useQuery({
    queryKey: ["voices", topicId],
    queryFn: () => api.voices(topicId!),
    enabled: open && !!topicId,
  })
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild><Button variant="outline" disabled={!topicId}><SlidersHorizontal/>个人文风档案</Button></DialogTrigger>
    <DialogContent className="studio-dialog" aria-describedby={undefined}>
      <DialogTitle>个人文风档案</DialogTitle>
      <QueryError error={voices.error}/>
      {topicId && <VoiceForm topicId={topicId} articles={articles} voices={voices.data ?? []}/>}
    </DialogContent>
  </Dialog>
}
