// 稿件详情：首屏 = 标题区（左）+ 封面（右）；正文做阅读排版；操作收进标题区，不散落在各卡片里。

import { Fragment, useEffect, useState, type FormEvent } from "react"
import { Link, Navigate, useLocation, useParams } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowLeft, Check, Copy, Download, ExternalLink, FilePenLine, ImageOff, Maximize2, Newspaper, X } from "lucide-react"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import { api, assetUrl, coverUrl, draftDownload, presenterVideoUrl, type ArticleDetail as Article } from "@/lib/api"
import { ArticleCover } from "@/components/article-cover"
import { articleStatus, hasCover, platformNames, typeNames } from "@/lib/article-labels"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import { creatorChannel } from "@/lib/creator-channels"
import { QueryError } from "@/components/query-error"
import { PlatformWorkLinks } from "@/components/platform-work-links"
import { NewsReviewResult } from "@/components/project-writing-review"
import { SeriesEditor } from "@/components/project-series"
import { StudioEditor } from "@/components/studio-editor"
import { ManuscriptWorkbench } from "@/components/manuscript-workbench"
import { ManuscriptReferencesPanel } from "@/components/manuscript-references"

const isLocalDraft = (article: Article) => article.status === "draft" && !article.extra?.platform_archive
// 封面和正文内嵌图不进素材区：封面在首屏，内嵌图在正文里，同一张图只出现一次。
const isCoverAsset = (path: string) => /(?:^|[\\/])(?:cover|[^\\/]*-cover)\.(?:jpe?g|png|webp)$/i.test(path)
const isInlineImage = (a: Article["assets"][number]) =>
  a.meta?.role === "cover" || a.meta?.role === "inline" || isCoverAsset(a.local_path)

function formatDate(value?: string | null) {
  if (!value) return ""
  const time = Date.parse(value) || Date.parse(value.replace(/年|月/g, "-").replace("日", "") + "+08:00")
  return time ? new Date(time).toLocaleDateString("zh-CN", { year: "numeric", month: "long", day: "numeric" }) : value
}

function useCopy() {
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), 2000)
    return () => clearTimeout(timer)
  }, [copied])
  return [copied, async (text: string) => {
    try { await navigator.clipboard.writeText(text); setCopied(true); return true } catch { return false }
  }] as const
}

function DraftEditor({ article, finish }: { article: Article; finish: (saved: boolean) => void }) {
  const client = useQueryClient()
  const [title, setTitle] = useState(article.title)
  const [body, setBody] = useState(article.body)
  const save = useMutation({
    mutationFn: () => api.saveDraft(article.id, { title, body, updated_at: article.updated_at }),
    onSuccess: saved => {
      client.setQueryData(["article", article.id], saved)
      void client.invalidateQueries({ queryKey: ["articles"] })
      void client.invalidateQueries({ queryKey: ["editorial", article.id] })
      void client.invalidateQueries({ queryKey: ["edition-approvals", article.id] })
      finish(true)
    },
  })
  function submit(e: FormEvent) {
    e.preventDefault()
    save.mutate()
  }
  return <form className="space-y-3" onSubmit={submit}>
    <Label htmlFor="draft-title">标题</Label>
    <Input id="draft-title" maxLength={256} required value={title} onChange={e => setTitle(e.target.value)}/>
    <Label htmlFor="draft-body">正文</Label>
    <Textarea id="draft-body" className="min-h-[60vh] font-mono text-sm leading-7" value={body} onChange={e => setBody(e.target.value)}/>
    <QueryError error={save.error}/>
    <div className="flex flex-wrap gap-2">
      <Button disabled={save.isPending || !title.trim()}>{save.isPending ? "正在保存…" : "保存草稿"}</Button>
      <Button variant="outline" type="button" disabled={save.isPending} onClick={() => finish(false)}>取消</Button>
      <span className="self-center text-xs text-muted-foreground">支持 Markdown。保存后可在下方预览排版效果。</span>
    </div>
  </form>
}

function Presenter({ article }: { article: Article }) {
  const client = useQueryClient()
  const key = ["presenter", article.id]
  const status = useQuery({ queryKey: key, queryFn: () => api.presenterStatus(article.id) })
  const render = useMutation({
    mutationFn: () => api.renderPresenter(article.id),
    onSuccess: data => client.setQueryData(key, data),
    onError: () => { void client.invalidateQueries({ queryKey: key }) },
  })
  if (status.error) return <QueryError error={status.error}/>
  if (!status.data?.available || (!status.data.ready && article.status !== "draft")) return null
  const url = presenterVideoUrl(article.id)
  return <Card><CardHeader><CardTitle>数字人出镜</CardTitle></CardHeader><CardContent className="space-y-3">
    {status.data.ready ? <>
      <video aria-label="数字人讲解视频" className="max-h-[65vh] max-w-full rounded-lg" src={url} controls playsInline preload="metadata"/>
      <Button asChild variant="outline" size="sm"><a href={url} download={`数字人讲解-${article.id}.mp4`}>下载数字人版 MP4</a></Button>
    </> : <>
      <p className="text-sm text-muted-foreground">用本稿已有的普通话配音和图卡，在本机生成动画主播出镜版。</p>
      <Button onClick={() => render.mutate()} disabled={render.isPending}>{render.isPending ? "正在本机渲染…" : "生成数字人版"}</Button>
      <QueryError error={render.error}/>
    </>}
  </CardContent></Card>
}

// 正文：新闻稿是 Markdown（标题/加粗/链接/列表），归档作品常常只有摘要；不渲染原始 HTML。
function ArticleBody({ article }: { article: Article }) {
  const archive = article.extra?.platform_archive
  const text = article.body || archive?.summary || ""
  if (!text) return <p className="text-sm text-muted-foreground">本地没有收录正文，请到原平台查看。</p>
  const isMarkdown = !archive && /(^|\n)#{1,6}\s|\*\*[^*\n]+\*\*|\[[^\]\n]+\]\([^)\n]+\)|(^|\n)\s*[-*]\s|(^|\n)\d+\.\s/.test(text)
  const link = ({ href, children }: { href?: string; children?: React.ReactNode }) => {
    const external = /^https?:\/\//i.test(href ?? "")
    return <a href={href} target={external ? "_blank" : undefined} rel={external ? "noreferrer" : undefined}>{children}</a>
  }
  if (isMarkdown) return <div className="prose-article">
    <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={{ a: link }}>{text}</ReactMarkdown>
  </div>
  if (archive) return <div className="text-[15px] leading-8 text-muted-foreground">{text}</div>
  return <div className="whitespace-pre-wrap break-words text-[15px] leading-8">{text}</div>
}

// 点封面在弹层里看大图。Radix Dialog 自带 Esc / 点遮罩关闭、焦点管理和滚动锁定。
function CoverLightbox({ src, alt, open, onOpenChange }: { src: string; alt: string; open: boolean; onOpenChange: (open: boolean) => void }) {
  return <Dialog open={open} onOpenChange={onOpenChange}>
    <DialogContent showCloseButton={false} className="max-w-[min(96vw,1280px)] gap-0 border-0 bg-black/95 p-2 sm:max-w-[min(96vw,1280px)]">
      <DialogTitle className="sr-only">{alt}</DialogTitle>
      <img src={src} alt={alt} className="max-h-[90vh] w-full rounded-md object-contain"/>
    </DialogContent>
  </Dialog>
}

// 稿件素材：跳过封面（封面已在首屏展示，同一张图不出现两次）。
function Media({ article }: { article: Article }) {
  const [failed, setFailed] = useState<number[]>([])
  const [lightbox, setLightbox] = useState<{ url: string; alt: string } | null>(null)
  const assets = article.assets.filter(a => a.asset_type !== "image" || !isInlineImage(a))
  if (!assets.length) return null
  return <Card>
    <CardHeader><CardTitle>稿件素材 <span className="font-normal text-muted-foreground">· {assets.length}</span></CardTitle></CardHeader>
    <CardContent>
      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        {assets.map((asset, index) => {
          const url = assetUrl(article.id, asset.id)
          const name = asset.local_path.split(/[\\/]/).pop()
          const onError = () => setFailed(ids => ids.includes(asset.id) ? ids : [...ids, asset.id])
          const isFailed = failed.includes(asset.id)
          return <li key={asset.id}>
            {isFailed ? <div className="flex aspect-[4/3] items-center justify-center rounded-lg border border-dashed text-muted-foreground"><ImageOff className="size-5"/></div> :
              asset.asset_type === "image" ? <button type="button" onClick={() => setLightbox({ url, alt: `稿件配图 ${index + 1}` })}
                  className="group block w-full overflow-hidden rounded-lg border bg-background focus-visible:ring-2 focus-visible:ring-ring">
                <img className="aspect-[4/3] w-full object-cover transition-opacity group-hover:opacity-90" src={url} alt={`稿件配图 ${index + 1}`} loading="lazy" decoding="async" onError={onError}/>
              </button> : asset.asset_type === "video" ? <video className="max-h-[60vh] w-full rounded-lg border bg-black" src={url} controls preload="metadata" onError={onError}/> :
                asset.asset_type === "audio" ? <audio className="w-full" src={url} controls onError={onError}/> : null}
            <p className="mt-1.5 truncate text-xs text-muted-foreground" title={name}>{name}</p>
          </li>
        })}
      </ul>
      {lightbox && <CoverLightbox src={lightbox.url} alt={lightbox.alt} open onOpenChange={open => { if (!open) setLightbox(null) }}/>}
    </CardContent>
  </Card>
}

function Detail({ article }: { article: Article }) {
  const [editing, setEditing] = useState(false)
  const [saved, setSaved] = useState(false)
  const [coverOpen, setCoverOpen] = useState(false)
  const [copied, copy] = useCopy()
  const channel = creatorChannel(article.target_platforms[0])
  const review = article.extra?.editorial_review
  const lineQ = useQuery({ queryKey: ["editorial-line"], queryFn: api.editorialLine, enabled: !!review, staleTime: 0 })
  const reviewStale = Boolean(review && lineQ.data && review.line_hash !== lineQ.data.line_hash)
  const archive = article.extra?.platform_archive
  const source = article.extra?._tech_news?.source_url ?? article.extra?.candidate_angle?.source_url
  const github = article.extra?._tech_news?.github_target
  const localDraft = isLocalDraft(article)
  const platforms = article.target_platforms.map(p => platformNames[p] ?? p)
  const date = archive?.date ?? article.created_at
  // 归档作品：本地只有封面和摘要；没有任何可读内容的（如视频号视频）不渲染空正文卡片
  const archiveText = archive?.summary
  const hasBody = Boolean(article.body) || Boolean(archiveText)
  const downloadable = article.assets.length > 0 || Boolean(article.body)
  const renderedVideo = article.assets.some(asset => asset.asset_type === "video" && asset.meta?.role === "render")
  const bodyTitle = editing ? "编辑草稿" : renderedVideo ? "作品简介" : article.content_type === "video" ? "口播稿" : archive ? "摘要" : "正文"
  const meta = [
    archive ? null : typeNames[article.content_type] ?? article.content_type,
    formatDate(date),
    archive?.account,
  ].filter(Boolean)

  return <>
    <header className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,420px)] lg:gap-10">
      <div className="min-w-0 space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary">{articleStatus(article)}</Badge>
          {platforms.map(p => <Badge key={p} variant="outline">{p}</Badge>)}
        </div>
        <h1 className="text-balance text-3xl font-semibold leading-tight tracking-tight lg:text-[2rem]">{article.title}</h1>
        <dl className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
          {meta.filter(Boolean).map((item, i) => <Fragment key={item}>
            {i > 0 && <span aria-hidden="true" className="text-border">·</span>}
            <dd>{item}</dd>
          </Fragment>)}
        </dl>
        <SeriesEditor key={article.id} article={article}/>
        {(article.extra?.project_news || article.extra?.candidate_angle) && localDraft &&
          <NewsReviewResult topicId={article.topic_id} articleId={article.id}/>}
        {source && /^https?:\/\//i.test(source) && <a href={source} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground">
          <Newspaper className="size-3.5"/>新闻原文
        </a>}
      </div>

      {hasCover(article) && <div className="relative lg:justify-self-end">
        <button type="button" onClick={() => setCoverOpen(true)} aria-label="查看封面大图"
          className="group block w-full overflow-hidden rounded-xl border bg-background shadow-sm focus-visible:ring-2 focus-visible:ring-ring">
          <ArticleCover id={article.id} title={article.title} priority className="aspect-video object-cover"/>
          <span className="absolute right-3 bottom-3 inline-flex items-center gap-1 rounded-md bg-black/70 px-2 py-1 text-xs text-white opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
            <Maximize2 className="size-3"/>查看大图
          </span>
        </button>
      </div>}
    </header>
    <CoverLightbox src={coverUrl(article.id)} alt={`${article.title} · 封面`} open={coverOpen} onOpenChange={setCoverOpen}/>

    <div className="flex flex-wrap items-center gap-2">
      {localDraft && (editing
        ? null
        : <Button onClick={() => { setEditing(true); setSaved(false) }}><FilePenLine/>编辑草稿</Button>)}
      {downloadable && <Button variant="outline" asChild><a href={draftDownload(article.id)} download><Download/>下载素材包</a></Button>}
      {article.body && <Button variant="outline" onClick={() => void copy(article.body)}>{copied ? <Check/> : <Copy/>}{copied ? "已复制" : "复制正文"}</Button>}
    </div>
    <PlatformWorkLinks article={article} variant="actions"/>
    {!editing && <ManuscriptWorkbench article={article} showMediaDownload={false}/>}
    {!editing && !archive && ["long_article", "image_text"].includes(article.content_type) &&
      <ManuscriptReferencesPanel article={article} editable={localDraft}/>}

    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_280px]">
      {(editing || hasBody) && <Card>
        <CardHeader><CardTitle>{bodyTitle}</CardTitle></CardHeader>
        <CardContent>
          {editing ? <DraftEditor article={article} finish={didSave => { setEditing(false); setSaved(didSave) }}/> : <ArticleBody article={article}/>}
          {saved && !editing && <p role="status" className="mt-4 text-sm text-muted-foreground">已保存到本地草稿库。</p>}
        </CardContent>
      </Card>}

      <aside className="space-y-4 lg:sticky lg:top-20">
        {archive && !localDraft && <Card className="py-5"><CardHeader><CardTitle className="text-sm">关于这篇作品</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
          <p className="text-muted-foreground">{archiveText || article.body
            ? "从平台收录的历史作品。本地保存封面和摘要，完整内容在原平台，用上方链接打开。"
            : "从平台收录的历史作品。本地只记录了作品信息，内容请在原平台查看。"}</p>
        </CardContent></Card>}

        {localDraft && channel && <Card className="py-5"><CardHeader><CardTitle className="text-sm">到平台审稿</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
          <p className="text-muted-foreground">{channel.auth}</p>
          <div className="flex flex-wrap gap-2">
            <Button asChild size="sm"><a href={channel.url} target="_blank" rel="noreferrer">{channel.entry}<ExternalLink/></a></Button>
          </div>
        </CardContent></Card>}

        {localDraft && article.target_platforms.includes("github_pages") && <Card className="py-5"><CardHeader><CardTitle className="text-sm">到 GitHub 发布</CardTitle></CardHeader><CardContent className="space-y-3 text-sm">
          <p className="text-muted-foreground">下载 Markdown 和素材，推送到仓库后由 GitHub Pages 渲染。</p>
          {github && <a className="inline-flex items-center gap-1.5 font-medium underline underline-offset-4" href={`https://github.com/${github}`} target="_blank" rel="noreferrer"><ExternalLink className="size-3.5"/>{github}</a>}
        </CardContent></Card>}

        {review && <Card className="py-5" data-testid="editorial-review">
          <CardHeader><CardTitle className="text-sm">内容路线审核</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-sm">
            {reviewStale
              ? <p className="text-muted-foreground">路线已修改，这篇需要重新审查。<Link className="underline underline-offset-4" to="/line">去审查</Link></p>
              : review.conforms
                ? <p className="inline-flex items-center gap-1.5 text-emerald-400"><Check className="size-4"/>符合路线 · {review.column}</p>
                : <>
                    <p className="inline-flex items-center gap-1.5 text-destructive"><X className="size-4"/>不符合路线，不能发布</p>
                    <p className="text-muted-foreground">{review.reason}</p>
                    {review.fix && <p className="text-muted-foreground"><span className="text-foreground">怎么救：</span>{review.fix}</p>}
                  </>}
            <Link className="inline-flex items-center gap-1 underline underline-offset-4" to="/line">查看内容路线</Link>
          </CardContent>
        </Card>}

        <Card className="py-5"><CardHeader><CardTitle className="text-sm">稿件信息</CardTitle></CardHeader><CardContent>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
            <dt className="text-muted-foreground">稿件编号</dt><dd>#{article.id}</dd>
            <dt className="text-muted-foreground">入库时间</dt><dd>{new Date(article.created_at).toLocaleString("zh-CN", { hour12: false })}</dd>
            <dt className="text-muted-foreground">最近更新</dt><dd>{new Date(article.updated_at).toLocaleString("zh-CN", { hour12: false })}</dd>
            {article.scheduled_at && <><dt className="text-muted-foreground">排程时间</dt><dd>{new Date(article.scheduled_at).toLocaleString("zh-CN", { hour12: false })}</dd></>}
            {archive?.private && <><dt className="text-muted-foreground">可见性</dt><dd>仅自己可见</dd></>}
          </dl>
        </CardContent></Card>
      </aside>
    </div>

    <Media article={article}/>
    {article.extra?._tech_news?.edition === "video" && <Presenter article={article}/>}
  </>
}

export default function ArticleDetail() {
  const id = Number(useParams().id)
  const { search } = useLocation()
  const result = useQuery({ queryKey: ["article", id], queryFn: () => api.article(id), retry: false })
  const params = new URLSearchParams(search)
  if (result.data && params.get("topic") !== String(result.data.topic_id)) {
    params.set("topic", String(result.data.topic_id))
    return <Navigate replace to={"/articles/"+id+"?"+params.toString()}/>
  }
  if (result.data && params.has("review")) return <Navigate replace to={"/reviews?"+params.toString()}/>
  if (result.data && isLocalDraft(result.data) && ["image_text","long_article"].includes(result.data.content_type) && params.get("view")!=="detail"){
    return <StudioEditor key={id} article={result.data}/>
  }
  const back = "/articles"+(result.data ? "?topic="+result.data.topic_id : search)
  return <section className="mx-auto max-w-6xl space-y-6">
    <Link className="inline-flex items-center gap-2 text-sm text-muted-foreground transition-colors hover:text-foreground" to={back}>
      <ArrowLeft className="size-4"/>返回文章库
    </Link>
    {result.error ? <QueryError error={result.error}/> : result.data ? <Detail key={id} article={result.data}/> : <>
      <div className="space-y-4">
        <Skeleton className="h-6 w-40"/>
        <Skeleton className="h-10 w-4/5"/>
        <Skeleton className="h-4 w-1/2"/>
      </div>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_280px]">
        <Skeleton className="h-96"/>
        <Skeleton className="h-64"/>
      </div>
    </>}
  </section>
}
