import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link } from "react-router-dom"
import { api, type TrialChoice, type VoiceCandidate, type VoiceEdit, type VoiceSample, type VoiceSource, type WritingVoice } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Label } from "@/components/ui/label"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { QueryError } from "@/components/query-error"

type CandidateFile = VoiceSample & { selected: boolean }
const compact = (text: string) => text.normalize("NFC").replace(/\s/g, "")
const note = "text-sm text-muted-foreground"

async function readFiles(files: File[]) {
  const samples: VoiceSample[] = []
  const issues: string[] = []
  let bytes = 0
  for (const file of files.slice(0, 200)) {
    const name = file.webkitRelativePath || file.name
    if (!/\.(md|markdown|txt)$/i.test(name)) {
      issues.push(name + "：仅支持 Markdown / TXT")
      continue
    }
    if (bytes + file.size > 1024 * 1024) {
      issues.push(name + "：超过本次 1 MiB 读取上限")
      continue
    }
    try {
      const body = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer()).trim()
      if (!body) throw new Error()
      samples.push({name, body})
      bytes += file.size
    } catch { issues.push(name + "：无法读取、正文为空或编码不是 UTF-8") }
  }
  if (files.length > 200) issues.push("仅预览前 200 项，请选择更小的目录")
  return { samples, issues }
}

function Evidence({ item, topic }: { item: VoiceEdit; topic: number }) {
  return <li className="space-y-1 border-l-2 pl-3 text-sm">
    <Link className="underline" to={'/articles/' + item.article_id + '?topic=' + topic}>{item.title} · {item.revision.slice(0, 8)}</Link>
    <p>建议稿 · {item.before}</p><p>人工定稿 · {item.after}</p>
  </li>
}

function RecurringEdits({ topic, onAdopt }: { topic: number; onAdopt: (candidate: VoiceCandidate) => void }) {
  const client = useQueryClient()
  const result = useQuery({queryKey: ["voice-edits", topic], queryFn: () => api.recurringEdits(topic)})
  const ignore = useMutation({mutationFn: (id: string) => api.ignoreVoiceRule(topic, id),
    onSuccess: () => client.invalidateQueries({queryKey: ["voice-edits", topic]})})
  return <div className="space-y-3">
    <QueryError error={result.error || ignore.error}/>
    {result.isLoading && <p role="status">正在读取人工定稿…</p>}
    {result.data?.candidates.map(c => <div className="space-y-2 rounded-md border p-3" key={c.id}>
      <p className="font-medium">{c.rule}</p>
      <details><summary className="cursor-pointer text-sm">{c.examples.length} 篇稿件的修改依据</summary>
        <ul className="space-y-2 pt-2">{c.examples.map(e => <Evidence key={e.article_id} item={e} topic={topic}/>)}</ul>
      </details>
      <div className="flex gap-2"><Button type="button" size="sm" variant="outline" onClick={() => onAdopt(c)}>加入候选规则</Button>
        <Button type="button" size="sm" variant="ghost" disabled={ignore.isPending} onClick={() => ignore.mutate(c.id)}>忽略</Button></div>
    </div>)}
    {result.data && !result.data.candidates.length && <p className={note}>暂无跨两篇以上稿件重复出现的措辞改法。</p>}
    {!!result.data?.facts.length && <details><summary className="cursor-pointer text-sm">事实纠错（{result.data.facts.length} 处）</summary>
      <ul className="space-y-2 pt-2">{result.data.facts.map((e, i) => <Evidence key={i} item={e} topic={topic}/>)}</ul>
    </details>}
    {!!result.data?.unpaired && <p className={note}>{result.data.unpaired} 个定稿版本缺少对应建议稿，已跳过。</p>}
  </div>
}

export function VoiceStudio({ topic, voices }: { topic: number; voices: WritingVoice[] }) {
  const client = useQueryClient()
  const [files, setFiles] = useState<CandidateFile[]>([])
  const [issues, setIssues] = useState<string[]>([])
  const [path, setPath] = useState("")
  const [baseline, setBaseline] = useState("")
  const [name, setName] = useState("")
  const [rules, setRules] = useState("")
  const [sources, setSources] = useState<VoiceSource[]>([])
  const [analyzedSamples, setAnalyzedSamples] = useState<VoiceSample[]>([])
  const [body, setBody] = useState("")
  const [showEdits, setShowEdits] = useState(false)
  const selected = files.filter(f => f.selected).map(({name, body}) => ({name, body}))

  const ingest = useMutation({
    mutationFn: (input: string | File[]) => typeof input === "string" ? api.localVoiceFiles(topic, input) : readFiles(input),
    onSuccess: data => {
      const items = [...files]
      const notes = [...issues, ...data.issues]
      const seen = new Map(items.map(f => [compact(f.body), f.name]))
      for (const sample of data.samples) {
        const hash = compact(sample.body)
        if (seen.has(hash)) notes.push(sample.name + "：正文与 " + seen.get(hash) + " 重复")
        else {
          seen.set(hash, sample.name)
          items.push({...sample, selected: true})
        }
      }
      setPath("")
      setFiles(items)
      setIssues(notes)
    },
  })
  const analyze = useMutation({mutationFn: () => api.analyzeWithCodex(topic, selected),
    onSuccess: data => { setRules(data.rules); setSources(data.sources); setAnalyzedSamples(selected); resetTrial() }})
  const trial = useMutation({mutationFn: () => api.voiceTrial(topic, {body, baseline: baseline || null, rules, sources, samples: analyzedSamples})})
  const reveal = useMutation({mutationFn: (choice: TrialChoice) => api.revealTrial(topic, trial.data!.id, choice)})
  const save = useMutation({mutationFn: () => api.saveVoice({name, rules, sources}, topic),
    onSuccess: () => client.invalidateQueries({queryKey: ["voices", topic]})})
  const busy = ingest.isPending || analyze.isPending || trial.isPending || reveal.isPending || save.isPending
  function resetTrial() { trial.reset(); reveal.reset(); save.reset() }
  function load(version: string) {
    const current = voices.find(v => v.version === version)
    setBaseline(version); setName(current?.name ?? ""); setRules(current?.rules ?? "")
    setSources(current?.sources ?? []); setAnalyzedSamples([]); resetTrial(); analyze.reset()
  }
  function adopt(candidate: VoiceCandidate) {
    if (!rules.split("\n").includes(candidate.rule)) setRules([rules, candidate.rule].filter(Boolean).join("\n"))
    const combined = new Map(sources.map(s => [s.content_sha256, s]))
    for (const {source, before, after, article_id, revision} of candidate.examples) {
      const prior = combined.get(source.content_sha256) ?? source
      const examples = prior.examples ?? []
      if (!examples.some(e => e.rule === candidate.rule && e.quote === after)) {
        combined.set(source.content_sha256, {...prior, examples: [...examples, {rule: candidate.rule, quote: after, before, article_id, revision}]})
      }
    }
    setSources([...combined.values()]); resetTrial()
  }
  function acceptFiles(list: FileList | null) { if (list?.length) ingest.mutate(Array.from(list)) }
  return <fieldset disabled={busy} className="space-y-4">
    <div className="space-y-2"><Label htmlFor="studio-baseline">当前文风版本</Label>
      <FieldSelect id="studio-baseline" value={baseline || "new"} onValueChange={v => load(v === "new" ? "" : v)}>
        <SelectItem value="new">首次建档（与原稿对照）</SelectItem>
        {voices.map(v => <SelectItem key={v.version} value={v.version}>{v.name} · {v.version.slice(0, 8)}</SelectItem>)}
      </FieldSelect></div>
    <div className="space-y-2"><h3 className="font-medium">选择代表作</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm">选择文件<Input type="file" multiple accept=".md,.markdown,.txt"
          onChange={e => {acceptFiles(e.target.files); e.target.value = ""}}/></label>
        <label className="grid gap-1 text-sm">选择文件夹<Input type="file" multiple {...{webkitdirectory: ""}}
          onChange={e => {acceptFiles(e.target.files); e.target.value = ""}}/></label>
      </div>
      <label className="grid gap-1 text-sm">本机文件或文件夹路径
        <div className="flex flex-wrap gap-2"><Input className="min-w-32 flex-1" value={path} onChange={e => setPath(e.target.value)}/>
          <Button type="button" variant="outline" disabled={!path.trim()} onClick={() => ingest.mutate(path.trim())}>读取路径</Button></div></label>
      {files.length > 0 && <ul className="max-h-48 overflow-auto">{files.map((file, i) => <li key={i}>
        <label className="flex items-center gap-2 py-1 text-sm"><input type="checkbox" checked={file.selected}
          onChange={e => setFiles(files.map((f,j) => j === i ? {...f, selected:e.target.checked} : f))}/><span className="break-all">{file.name}</span></label>
      </li>)}</ul>}
      {issues.length > 0 && <details><summary className="cursor-pointer text-sm">跳过的文件（{issues.length}）</summary>
        <ul className="max-h-36 overflow-auto text-sm">{issues.map((s,i) => <li key={i}>{s}</li>)}</ul></details>}
      <p className={note}>分析时，本机 Codex 会将勾选的作品正文发给它配置的模型服务。试写时会发送试写稿和相应规则。</p>
      <Button variant="outline" disabled={!selected.length} onClick={() => analyze.mutate()}>
        {analyze.isPending ? "Codex 正在分析…" : "用 Codex 分析"}（{selected.length} 篇）</Button>
      <QueryError error={ingest.error || analyze.error}/>
    </div>
    <div className="space-y-2 border-t pt-3"><Button variant="outline" aria-expanded={showEdits} onClick={() => setShowEdits(!showEdits)}>
      从人工定稿学习</Button>
      {showEdits && <RecurringEdits topic={topic} onAdopt={adopt}/>}</div>
    {sources.length > 0 && <div className="space-y-3 border-t pt-3">
      <details><summary className="cursor-pointer text-sm">规则来源与原句（{sources.length} 篇）</summary>
        <ul className="space-y-2 pt-2">{sources.map(s => <li className="break-words text-sm" key={s.content_sha256}>
          <strong>{s.file}</strong> · {s.characters} 字
          {s.examples?.map((e,i) => <div key={i}><p>{e.rule} · 「{e.quote}」</p>
            {e.article_id && <p>建议原句 · {e.before} · <Link className="underline" to={'/articles/'+e.article_id+'?topic='+topic}>定稿 {e.revision?.slice(0,8)}</Link></p>}
          </div>)}</li>)}</ul>
      </details>
      <Label htmlFor="studio-rules">候选规则</Label><Textarea id="studio-rules" rows={5} value={rules}
        onChange={e => {setRules(e.target.value); if (!reveal.isSuccess) resetTrial(); else save.reset()}}/>
      <Label htmlFor="studio-holdout">另选一段新稿试写</Label><Textarea id="studio-holdout" rows={4} maxLength={15000} value={body}
        onChange={e => {setBody(e.target.value); resetTrial()}}/>
      <Button variant="outline" disabled={!body.trim() || !rules.trim()} onClick={() => {resetTrial(); trial.mutate()}}>
        {trial.isPending ? "Codex 正在试写…" : "生成匿名试写"}</Button>
      <QueryError error={trial.error || reveal.error}/>
      {trial.data && <><div className="grid gap-3 sm:grid-cols-2">{trial.data.bodies.map((text,i) => <section key={i} className="min-w-0 space-y-2 rounded-md border p-3">
        <h4 className="font-medium">{i ? "乙" : "甲"} {reveal.data?.variants[i].label} {reveal.data?.variants[i].version?.slice(0,8)}</h4>
        <p className="whitespace-pre-wrap break-words text-sm">{text}</p>
        {reveal.data ? <details><summary className="cursor-pointer text-sm">与原稿的差异</summary>
          <pre className="whitespace-pre-wrap break-all text-sm">{reveal.data.variants[i].diff.join("\n") || "与原稿一致"}</pre></details> :
          <Button size="sm" variant="outline" onClick={() => reveal.mutate(i ? "B" : "A")}>我选{i ? "乙" : "甲"}</Button>}
      </section>)}</div>
        {!reveal.data && <Button variant="ghost" onClick={() => reveal.mutate("neither")}>都不合适</Button>}
      </>}
      {reveal.data && <><p role="status" className={note}>已揭晓 · {({A:"选择甲",B:"选择乙",neither:"都不合适"})[reveal.data.choice]}。可继续修订候选规则并另存版本。</p>
        <Label htmlFor="studio-voice-name">版本名称</Label><Input id="studio-voice-name" value={name} maxLength={128} onChange={e => {setName(e.target.value); save.reset()}}/>
        <Button disabled={!name.trim() || !rules.trim() || save.isSuccess} onClick={() => save.mutate()}>保存候选文风版本</Button>
        <QueryError error={save.error}/>{save.data && <p role="status">{save.data.name} · 已保存 {save.data.version.slice(0,8)}</p>}
      </>}
    </div>}
  </fieldset>
}
