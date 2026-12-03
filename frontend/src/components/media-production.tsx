import { useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Link } from "react-router-dom"
import { ArrowUpRight } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { QueryError } from "@/components/query-error"
import { assetUrl, post, request, type ArticleDetail, type Editorial } from "@/lib/api"

const inputs = {
  visual: { label: "画面", fallback: "使用标题卡", accept: ".png,.jpg,.jpeg,.webp,.gif,.mp4,.webm", types: ["image", "video"] },
  voiceover: { label: "配音", fallback: "用当前文稿合成中文配音", accept: ".mp3,.wav", types: ["audio"] },
  music: { label: "配乐", fallback: "仅使用配音", accept: ".mp3,.wav", types: ["audio"] },
}
type Role = keyof typeof inputs
type Choice = Partial<Record<Role, string>>
type Production = NonNullable<Editorial["renders"]>[string]

export function MediaProduction({ article, state }: { article: ArticleDetail; state: Editorial }) {
  const client = useQueryClient()
  const [selected, setSelected] = useState<Choice>({})
  const [fade, setFade] = useState(true)
  const [title, setTitle] = useState(article.title.slice(0, 79))
  const [description, setDescription] = useState((article.body.replace(/\s+/g, " ").trim() || article.title).slice(0, 249))
  const [tags, setTags] = useState("创作记录")
  const [zone, setZone] = useState("138")
  const video = state.media_kind === "video"
  const roles: Role[] = video ? ["visual", "voiceover", "music"] : ["voiceover", "music"]
  const base = `/topics/${article.topic_id}/articles/${article.id}`
  const outputs = Object.values(state.renders ?? {}).reverse()
  const outputName = video ? "视频成片" : "播客音频"

  function choice(role: Role) {
    const initial = role === "visual" ? article.assets.find(asset => inputs.visual.types.includes(asset.asset_type)) : undefined
    return selected[role] ?? (initial ? String(initial.id) : "none")
  }

  async function refresh() {
    await Promise.all([
      client.invalidateQueries({ queryKey: ["editorial", article.id] }),
      client.invalidateQueries({ queryKey: ["article", article.id] }),
      client.invalidateQueries({ queryKey: ["articles"] }),
    ])
  }
  const upload = useMutation({
    mutationFn: async ({ role, file }: { role: Role; file: File }) => {
      const form = new FormData()
      form.set("role", role)
      form.set("file", file)
      form.set("updated_at", state.updated_at)
      return request<{ id: number }>(base + "/media-inputs", { method: "POST", body: form })
    },
    onSuccess: async (result, { role }) => {
      await refresh()
      setSelected(values => ({ ...values, [role]: String(result.id) }))
    },
  })
  const produce = useMutation({
    mutationFn: () => post<Production>(base + "/media-render", {
      updated_at: state.updated_at, fade: video && fade,
      generate_music: choice("music") === "generated",
      submission: video ? { title: title.trim(), desc: description.trim(), tags: tags.split(/[,，、]/).map(tag => tag.trim()).filter(Boolean), tid: Number(zone) } : null,
      ...Object.fromEntries(roles.map(role => [role, /^\d+$/.test(choice(role)) ? Number(choice(role)) : null])),
    }),
    onSuccess: refresh,
  })
  const busy = upload.isPending || produce.isPending
  return <section className="master-section">
    <h3>{video ? "制作视频" : "制作播客"}</h3>
    {roles.map(role => {
      const field = inputs[role]
      return <div key={role} className="space-y-2">
        <Label htmlFor={"media-" + role}>{field.label}</Label>
        <FieldSelect id={"media-" + role} value={choice(role)} disabled={busy}
          onValueChange={value => setSelected(values => ({ ...values, [role]: value }))}>
          <SelectItem value="none">{field.fallback}</SelectItem>
          {role === "music" && <SelectItem value="generated">本机合成和弦配乐</SelectItem>}
          {article.assets.filter(asset => field.types.includes(asset.asset_type)).map(asset =>
            <SelectItem key={asset.id} value={String(asset.id)}>{asset.meta?.name || field.label + " #" + asset.id}</SelectItem>)}
        </FieldSelect>
        <input type="file" aria-label={"上传" + field.label} accept={field.accept} disabled={busy}
          className="block w-full text-sm text-muted-foreground file:mr-2 file:rounded-md file:border file:px-2 file:py-1"
          onChange={event => {
            const file = event.target.files?.[0]
            event.target.value = ""
            if (file) upload.mutate({ role, file })
          }}/>
      </div>
    })}
    {video && <label className="flex items-center gap-2 text-sm">
      <input type="checkbox" checked={fade} disabled={busy} onChange={event => setFade(event.target.checked)}/>片头淡入
    </label>}
    {video && <fieldset className="space-y-2" disabled={busy}>
      <legend className="font-medium">投稿信息</legend>
      <Label htmlFor="media-title">投稿标题</Label>
      <Input id="media-title" value={title} onChange={event => setTitle(event.target.value)} maxLength={79}/>
      <Label htmlFor="media-description">作品简介</Label>
      <Textarea id="media-description" value={description} onChange={event => setDescription(event.target.value)} maxLength={249}/>
      <Label htmlFor="media-tags">标签（多个用逗号分隔）</Label>
      <Input id="media-tags" value={tags} onChange={event => setTags(event.target.value)} maxLength={199}/>
      <Label htmlFor="media-zone">B 站分区 ID</Label>
      <Input id="media-zone" type="number" min={1} value={zone} onChange={event => setZone(event.target.value)}/>
    </fieldset>}
    <Button disabled={busy} onClick={() => produce.mutate()}>{produce.isPending ? "正在本机制作…" : "生成" + outputName}</Button>
    {upload.isPending && <p role="status">正在保存{inputs[upload.variables.role].label}…</p>}
    <QueryError error={upload.error || produce.error}/>
    {outputs.map((output, index) => <div key={output.article_id} className="space-y-2">
      <Link className="master-edition-link" to={`/articles/${output.article_id}?topic=${article.topic_id}`}>
        {outputName} #{output.article_id} · {Math.round(output.duration)} 秒<ArrowUpRight size={15}/>
      </Link>
      {index === 0 && (video
        ? <video className="w-full rounded-md" controls preload="metadata" src={assetUrl(output.article_id, output.asset_id)}/>
        : <audio className="w-full" controls preload="metadata" src={assetUrl(output.article_id, output.asset_id)}/>)}
    </div>)}
  </section>
}
