import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { BookOpen, Monitor } from "lucide-react"
import { Button } from "@/components/ui/button"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { QueryError } from "@/components/query-error"
import { api, post, request, type WritingVoice } from "@/lib/api"
import { profileQuery, type WritingSettings, type WritingSnapshot as Snapshot } from "@/lib/project-writing"

type Method = Partial<Omit<WritingSettings, "default_voice" | "writing_agent">> & { voice?: { name: string; rules: string } }
type Template = { id: number; name: string; settings: Method }
const labels = { audience: "目标读者", columns: "栏目", instructions: "写作要求", roles: "编辑角色说明", voice: "默认文风规则" }
type MethodKey = keyof Method
const keys = Object.keys(labels) as MethodKey[]

function renderValue(settings: Method, key: MethodKey) {
  if (key === "voice") return settings.voice ? settings.voice.name + "\n" + settings.voice.rules : ""
  if (key === "columns") return settings.columns?.join("、") ?? ""
  return settings[key] ?? ""
}

type PreviewInput = { settings: WritingSettings; sample: string }
type PreviewResult = { body: string; explanation: string }

function WritingPreview({topicId, settings}: {topicId: number; settings: WritingSettings}) {
  const [sample, setSample] = useState("我们走访了社区的两家小店。店主都提到，读者最常问的是怎样判断一件新东西是否值得尝试。")
  const input = { settings, sample }
  const preview = useMutation({mutationFn: (data: PreviewInput) =>
    post<PreviewResult>(`/topics/${topicId}/writing-settings/preview`, data)})
  const sameInput = JSON.stringify(input) === JSON.stringify(preview.variables)
  const usable = settings.audience.trim() || settings.instructions.trim() || settings.roles.trim()
    || settings.columns.length || settings.default_voice
  return <details className="space-y-2">
    <summary className="cursor-pointer font-medium">用示例稿预览写作规则</summary>
    <label className="grid gap-1">示例稿原文<Textarea rows={4} maxLength={6000} value={sample}
      onChange={e=>setSample(e.target.value)}/></label>
    <p className="settings-note">试写会把这段示例和表单中的规则交给工作台配置的模型。</p>
    <Button type="button" variant="outline" disabled={preview.isPending || !sample.trim() || !usable}
      onClick={()=>preview.mutate(input)}>{preview.isPending ? "正在试写…" : "按当前规则试写"}</Button>
    {sameInput && <QueryError error={preview.error}/>}
    {sameInput && preview.data && <div role="status" className="space-y-2 border-l-2 pl-3">
      <h3 className="font-medium">试写结果</h3><p className="whitespace-pre-wrap">{preview.data.body}</p>
      <p className="settings-note">{preview.data.explanation}</p>
    </div>}
  </details>
}

function SettingsForm({ topicId, current, voices, onSaved }: { topicId: number; current: Snapshot; voices: WritingVoice[]; onSaved: (revision: number) => void }) {
  const [form, setForm] = useState(current.settings)
  const [columns, setColumns] = useState(form.columns.join("\n"))
  const settings = {...form, writing_agent: current.settings.writing_agent, columns: columns.split("\n").map(v=>v.trim()).filter(Boolean)}
  const cache = useQueryClient()
  const save = useMutation({
    mutationFn: () => request<Snapshot>(`/topics/${topicId}/writing-settings`, { method: "PUT",
      body: JSON.stringify({ revision: current.revision, settings }) }),
    onSuccess: data => { onSaved(data.revision); cache.setQueryData(profileQuery(topicId).queryKey, data) },
  })
  return <form className="settings-form" onSubmit={e=>{ e.preventDefault(); save.mutate() }}
    onChange={()=>onSaved(-1)}>
    <label>目标读者<Input maxLength={2000} value={form.audience} onChange={e=>setForm({...form, audience:e.target.value})}/></label>
    <label>栏目（每行一个）<Textarea rows={3} value={columns} onChange={e=>setColumns(e.target.value)}/></label>
    <label>写作要求<Textarea rows={4} maxLength={20000} value={form.instructions} onChange={e=>setForm({...form,instructions:e.target.value})}/></label>
    <label>编辑角色说明<Textarea rows={2} maxLength={4000} value={form.roles} onChange={e=>setForm({...form,roles:e.target.value})}/></label>
    <div><label htmlFor="default-writing-voice">默认文风</label>
      <FieldSelect id="default-writing-voice" value={form.default_voice || "none"} onValueChange={v=>{onSaved(-1); setForm({...form,default_voice:v==="none"?null:v})}}>
        <SelectItem value="none">每篇稿件单独选择</SelectItem>
        {voices.map(v=><SelectItem key={v.version} value={v.version}>{v.name} · {v.version.slice(0,8)}</SelectItem>)}
      </FieldSelect></div>
    <WritingPreview topicId={topicId} settings={settings}/>
    <div className="flex flex-wrap gap-2"><Button disabled={save.isPending}>保存写作设置</Button>
      {save.isError && <Button variant="outline" type="button" onClick={()=>cache.invalidateQueries({queryKey:profileQuery(topicId).queryKey})}>重新载入</Button>}</div>
    <QueryError error={save.error}/>
  </form>
}

function SaveTemplate({ topicId, current, voices }: { topicId: number; current: Snapshot; voices: WritingVoice[] }) {
  const cache = useQueryClient()
  const [selected, setSelected] = useState<MethodKey[]>([])
  const [name, setName] = useState("")
  const settings: Method = { ...current.settings, voice: voices.find(v=>v.version===current.settings.default_voice) }
  const save = useMutation({
    mutationFn: () => post<Template>(`/topics/${topicId}/writing-templates`, { name, fields: selected, revision: current.revision }),
    onSuccess: () => { setName(""); setSelected([]); return cache.invalidateQueries({queryKey:["writing-templates"]}) },
  })
  return <details className="mt-4"><summary className="cursor-pointer font-medium">另存为创作模板</summary>
    <form className="settings-form mt-3" onSubmit={e=>{e.preventDefault(); save.mutate()}}>
      <label>模板名称<Input value={name} maxLength={128} onChange={e=>setName(e.target.value)} required/></label>
      <fieldset className="space-y-2"><legend>选择要复制的已保存设置</legend>
        {keys.map(key=><div key={key}><label className="flex items-center gap-2">
          <input type="checkbox" checked={selected.includes(key)} disabled={!renderValue(settings,key)} onChange={e=>setSelected(
            e.target.checked ? [...selected,key] : selected.filter(x=>x!==key))}/>{labels[key]}
        </label>{selected.includes(key) && <p className="whitespace-pre-wrap break-words text-sm">{renderValue(settings,key)}</p>}</div>)}
      </fieldset>
      <Button disabled={save.isPending || !selected.length || !name.trim()}>保存模板</Button>
      <QueryError error={save.error}/>{save.isSuccess && <p role="status">已保存「{save.data.name}」。</p>}
    </form></details>
}

export function LocalAgentPanel({ topicId }: { topicId: number }) {
  const query = profileQuery(topicId)
  const profile = useQuery(query)
  const codex = useQuery({
    queryKey: ["local-agent", "codex"],
    queryFn: () => request<{ state: "ready" | "signed_out" | "unavailable"; message: string }>("/local-agents/codex"),
    staleTime: 30_000,
  })
  const cache = useQueryClient()
  const active = profile.data?.settings.writing_agent === "codex_cli"
  const change = useMutation({
    mutationFn: (current: Snapshot) => request<Snapshot>(`/topics/${topicId}/writing-settings`, {
      method: "PUT", body: JSON.stringify({ revision: current.revision,
        settings: {...current.settings, writing_agent: active ? null : "codex_cli"} }),
    }),
    onSuccess: data => cache.setQueryData(query.queryKey, data),
    onError: () => void profile.refetch(),
  })
  return <section className="panel settings-section">
    <header><Monitor aria-hidden="true"/><h2>本机 Agent</h2></header>
    <p role="status">Codex · {codex.isFetching ? "检测中…" : codex.data?.message ?? "检测失败"}</p>
    {profile.data && <p className="settings-note">本项目写稿使用{active ? "本机 Codex" : "工作台默认模型"}。</p>}
    <div className="mt-3 flex flex-wrap gap-2">
      <Button disabled={!profile.data || change.isPending || (!active && codex.data?.state !== "ready")}
        onClick={() => profile.data && change.mutate(profile.data)}>
        {active ? "恢复工作台默认模型" : "用于本项目写稿"}</Button>
      <Button variant="outline" disabled={codex.isFetching} onClick={() => void codex.refetch()}>重新检测</Button>
    </div><QueryError error={codex.error || profile.error || change.error}/>
  </section>
}

export function ProjectWritingPanel({ topicId }: { topicId: number }) {
  const [saved, setSaved] = useState<number | null>(null)
  const query = useQuery(profileQuery(topicId))
  const voices = useQuery({queryKey:["voices",topicId],queryFn:()=>api.voices(topicId)})
  return <section className="panel settings-section"><header><BookOpen aria-hidden="true"/><h2>项目写作设置</h2></header>
    <QueryError error={query.error || voices.error}/>
    {query.data && voices.data && <>
      <SettingsForm key={JSON.stringify({...query.data.settings, writing_agent: undefined})} topicId={topicId} current={query.data} voices={voices.data} onSaved={setSaved}/>
      {saved===query.data.revision && <p role="status">写作设置已保存。</p>}
      <SaveTemplate key={"template:"+query.data.revision} topicId={topicId} current={query.data} voices={voices.data}/>
    </>}
  </section>
}

export function CreateProjectForm({ onCreated }: { onCreated: (id: number) => void }) {
  const list = useQuery({queryKey:["writing-templates"],queryFn:()=>request<Template[]>("/topics/writing-templates")})
  const [templateId, setTemplateId] = useState("blank")
  const [name, setName] = useState("")
  const current = list.data?.find(t=>String(t.id)===templateId)
  const cache = useQueryClient()
  const create = useMutation({
    mutationFn: () => templateId==="blank"
      ? api.createTopic({name:name.trim() || "我的创作", category:"general", keywords:[], target_platforms:[]})
      : post<{id:number}>(`/topics/writing-templates/${templateId}/projects`, {name:name.trim() || "我的创作"}),
    onSuccess: async t => { await cache.invalidateQueries({queryKey:["topics"]}); onCreated(t.id) },
  })
  return <form className="settings-form" onSubmit={e=>{e.preventDefault();create.mutate()}}>
      <label>新项目名称<Input maxLength={128} value={name} placeholder="默认「我的创作」" onChange={e=>setName(e.target.value)}/></label>
      {!!list.data?.length && <div><label htmlFor="new-project-template">创作模板</label>
        <FieldSelect id="new-project-template" value={templateId} onValueChange={setTemplateId}>
          <SelectItem value="blank">空白项目</SelectItem>
          {list.data.map(t=><SelectItem key={t.id} value={String(t.id)}>{t.name}</SelectItem>)}
        </FieldSelect></div>}
      {current && <dl>{keys.filter(k=>renderValue(current.settings,k)).map(k=><div className="mb-2" key={k}>
        <dt className="font-medium">{labels[k]}</dt><dd className="whitespace-pre-wrap break-words">{renderValue(current.settings,k)}</dd>
      </div>)}</dl>}
      <Button disabled={create.isPending}>{create.isPending ? "正在创建…" : "创建项目"}</Button>
      <QueryError error={list.error || create.error}/>
    </form>
}
