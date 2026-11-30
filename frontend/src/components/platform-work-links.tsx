import { useMutation } from "@tanstack/react-query"
import { ExternalLink } from "lucide-react"
import { QRCodeSVG } from "qrcode.react"
import { Button } from "@/components/ui/button"
import { api, type Article } from "@/lib/api"
import { platformNames } from "@/lib/article-labels"

// variant="actions" 用于详情页操作区（按钮外观）；默认是列表里的紧凑下划线链接。
export function PlatformWorkLinks({ article, variant = "inline" }: { article: Article; variant?: "inline" | "actions" }) {
  const draft = useMutation({ mutationFn: () => api.openPlatformDraft(article.id) })
  const ref = article.extra?.platform_archive
  const links = new Map((article.publication_links ?? []).map(l => [l.url, `${platformNames[l.platform] ?? l.platform}原文`]))
  if (ref?.url && /^https:\/\//.test(ref.url)) {
    let label = "查看平台原文"
    if (ref.kind === "draft") label = article.target_platforms.includes("github_pages") ? "查看 GitHub 草稿文件" : "打开平台草稿"
    if (ref.kind === "published" && article.target_platforms.includes("wechat_video")) label = "手机微信看视频"
    if (ref.kind === "draft" && article.target_platforms.includes("wechat_video") && ref.url.includes("/draftListManager#:~:text=")) {
      label = `在视频号草稿箱查看 · ${ref.date}`
    }
    if (ref.url.startsWith("https://creator.xiaohongshu.com/statistics/note-detail?")) label = "打开这篇笔记的创作后台"
    links.set(ref.url, label)
  }
  if (ref?.creator_url?.startsWith("https://creator.xiaohongshu.com/statistics/note-detail?")) {
    links.set(ref.creator_url, "打开这篇笔记的创作后台")
  }
  if (!ref?.wx_id && !links.size) return null
  const actions = variant === "actions"
  const style = actions ? undefined : "inline-flex items-center gap-1 text-sm underline underline-offset-4"
  const Link_ = ({ href, children }: { href: string; children: React.ReactNode }) => actions
    ? <Button variant="outline" asChild><a href={href} target="_blank" rel="noreferrer">{children}<ExternalLink/></a></Button>
    : <a className={style} href={href} target="_blank" rel="noreferrer">{children}<ExternalLink className="size-3"/></a>
  return <div className={actions ? "flex flex-wrap items-center gap-2" : "mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1"}>
    {Array.from(links, ([url, label]) => <Link_ key={url} href={url}>{label}</Link_>)}
    {ref?.kind === "published" && ref.url?.startsWith("https://") && article.target_platforms.includes("wechat_video") &&
      <details className={actions ? "relative text-sm" : "text-sm"}><summary className={actions ? "inline-flex h-9 cursor-pointer list-none items-center rounded-md border bg-background px-3 font-medium shadow-xs hover:bg-accent [&::-webkit-details-marker]:hidden" : "cursor-pointer underline"}>微信扫码</summary>
        <QRCodeSVG value={ref.url} size={156} marginSize={4} title={article.title} className="mt-2"/>
      </details>}
    {ref?.wx_id && <Button variant={actions ? "outline" : "link"} className={actions ? undefined : "h-auto gap-1 p-0 text-sm"} disabled={draft.isPending} onClick={() => draft.mutate()}>
      {draft.isPending ? "正在打开…" : "打开公众号草稿"}<ExternalLink/></Button>}
    {draft.isSuccess && <span role="status" className="text-xs">已在本机打开微信编辑器</span>}
    {draft.error && <span role="alert" className="text-xs text-destructive">{draft.error.message}</span>}
  </div>
}
