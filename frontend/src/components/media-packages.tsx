import { useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Link } from "react-router-dom"
import { ArrowUpRight, Download, Package } from "lucide-react"
import { draftDownload, post, type ArticleDetail, type Editorial } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { QueryError } from "@/components/query-error"
import { EditionApproval } from "@/components/edition-approval"
import { TikTokInbox } from "@/components/tiktok-inbox"
import { MediaProduction } from "@/components/media-production"

const names = { video: "视频分镜与口播稿", podcast: "播客录制稿", blog: "博客 Markdown" }
type Medium = keyof typeof names

export function MediaPackages({ article, state, canCreate }: {
  article: ArticleDetail; state: Editorial; canCreate: boolean
}) {
  const client = useQueryClient()
  const [medium, setMedium] = useState<Medium>("video")
  const packages = state.media_editions ?? {}
  const existing = state.final && packages[state.final]?.[medium]
  const create = useMutation({
    mutationFn: () => post<{ article_id: number }>(
      "/topics/"+article.topic_id+"/articles/"+article.id+"/media-editions", { medium, revision: state.final }
    ),
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ["editorial", article.id] }),
        client.invalidateQueries({ queryKey: ["article", article.id] }),
        client.invalidateQueries({ queryKey: ["articles"] }),
      ])
    },
  })
  return <section className="master-section">
    <h3><Package/>多媒介素材包</h3>
    {canCreate && <div className="space-y-2">
      <Label htmlFor="media-package-kind">从当前定稿生成</Label>
      <FieldSelect id="media-package-kind" value={medium} onValueChange={value => setMedium(value as Medium)}>
        {(Object.keys(names) as Medium[]).map(key => <SelectItem key={key} value={key}>{names[key]}</SelectItem>)}
      </FieldSelect>
      <Button variant="outline" disabled={create.isPending || !!existing} onClick={() => create.mutate()}>
        {create.isPending ? "正在生成…" : existing ? "此版本已生成" : "生成素材包"}
      </Button>
    </div>}
    <QueryError error={create.error}/>
    {Object.entries(packages).reverse().flatMap(([revision, editions]) =>
      Object.entries(editions).map(([kind, id]) => <div className="flex flex-wrap items-center gap-3" key={id}>
        <Link className="master-edition-link" to={"/articles/"+id+"?topic="+article.topic_id}>
          {names[kind as Medium]} · {revision.slice(0, 8)}<ArrowUpRight size={15}/></Link>
        <Button asChild variant="outline" size="sm"><a href={draftDownload(id!)} download>下载</a></Button>
      </div>))}
  </section>
}

export function MediaSource({ article, state, showDownload }: {
  article: ArticleDetail; state: Editorial; showDownload: boolean
}) {
  const parent = state.parent!
  return <section className="master-section">
    <h3><Package/>{state.rendered_from ? (state.media_kind === "video" ? "视频成片" : "播客音频") : names[state.media_kind!] + "素材包"}</h3>
    <Link className="master-edition-link" to={"/articles/"+parent.id+"?topic="+article.topic_id}>
      来源母稿 #{parent.id} · 定稿 {parent.revision.slice(0,8)}<ArrowUpRight size={15}/></Link>
    {showDownload && <Button asChild variant="outline"><a href={draftDownload(article.id)} download><Download/>下载素材包</a></Button>}
    {state.rendered_from && <Link className="master-edition-link" to={`/articles/${state.rendered_from}?topic=${article.topic_id}`}>返回制作素材包<ArrowUpRight size={15}/></Link>}
    {article.status === "draft" && !state.rendered_from && state.media_kind !== "blog" &&
      <MediaProduction key={article.id} article={article} state={state}/>}
    {state.rendered_from && state.media_kind === "video" && <TikTokInbox article={article}/>}
    {!!article.target_platforms.length && <EditionApproval article={article} issue={state.approval_issue}/>}
  </section>
}
