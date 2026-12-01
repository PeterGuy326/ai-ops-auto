import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link, useSearchParams } from "react-router-dom"
import { Button } from "@/components/ui/button"
import { SubscriptionSources } from "@/components/news-subscription-sources"
import { QueryError } from "@/components/query-error"
import { ArticleCover } from "@/components/article-cover"
import { api, request } from "@/lib/api"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { platformNames } from "@/lib/article-labels"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { ProjectNews } from "@/components/project-news"

const editions: Record<string, string> = { wechat: "公众号", zhihu: "知乎", xhs: "小红书", video: "讲解视频", github: "GitHub Pages" }
const states: Record<string, string> = { awaiting_reply: "待确认", approved: "已同意，待完成制作", not_sent: "待投递", delivery_uncertain: "待核验投递" }
const panel = "space-y-4 rounded-xl border bg-card p-5"
const heading = "text-lg font-semibold"
const subtle = "text-sm text-muted-foreground"

export default function News() {
  const {topicId} = useTopicFilter()
  const [params] = useSearchParams()
  if (params.has("topic") && !topicId) return <p role="alert">创作项目编号无效，请重新选择项目。</p>
  return topicId ? <ProjectNews key={topicId} topicId={topicId}/> : <LegacyNews/>
}

function LegacyNews() {
  const client = useQueryClient()
  const desk = useQuery({ queryKey: ["news-desk", undefined], queryFn: api.newsDesk, refetchOnWindowFocus: true })
  const scan = useMutation({ mutationFn: api.scanNews, onSuccess: () => client.invalidateQueries({queryKey: ["news-desk"]}) })
  const analysis = useMutation({mutationFn: api.analyzeNews})
  const [offer, setOffer] = useState<{ id: string; text: string; copied: boolean }>()
  async function copyOffer(id: string) {
    const text = `请在本项目执行 .venv/bin/ai-ops news offer ${id}，把这条官方新闻送审。`
    try {
      await navigator.clipboard.writeText(text)
      setOffer({ id, text, copied: true })
    } catch {
      setOffer({ id, text, copied: false })
    }
  }
  const d = desk.data
  if (!d) return desk.error ? <QueryError error={desk.error}/> : <p>正在读取订阅账本…</p>
  const groups = d.performance.groups
  const published = groups.reduce((n, g) => n + g.published, 0)
  const observed = groups.reduce((n, g) => n + g.observed, 0)
  const stamp = (value: string) => new Date(value).toLocaleString("zh-CN", {
    timeZone: d.timezone, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
  })
  const accountCount = Object.values(d.accounts).reduce((n, v) => n + v, 0)
  return <section className="mx-auto max-w-6xl space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-4">
      <div><h1 className="text-2xl font-semibold tracking-tight">科技热点工作台</h1>
        <p className={subtle}>{d.start} 至 {d.end} · {d.timezone}</p></div>
      <Button variant="outline" disabled={scan.isPending} onClick={() => scan.mutate()}>{scan.isPending ? "抓取中…" : "抓取一次订阅"}</Button>
    </header>
    <QueryError error={desk.error || scan.error}/>
    <LegacyProjectPicker key={d.default_project ?? "none"} current={d.default_project}/>
    {scan.isSuccess && <p role="status" className={subtle}>{Object.keys(scan.data.errors).length ? "部分抓取失败，请查看来源状态。" : "本次抓取完成。"}</p>}
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {([["近七天收录", d.story_count], ["选题处理中", d.pending.length], ["近七天完成套数", d.packages.length], ["已接账号", accountCount]] as const).map(([label, value]) =>
        <div key={label} className="rounded-xl border bg-card p-4"><p className={subtle}>{label}</p><strong className="mt-1 block text-2xl tabular-nums">{value}</strong></div>)}
    </div>
    <div className="grid items-start gap-5 lg:grid-cols-[3fr_2fr]">
      <section className={panel}><h2 className={heading}>待处理选题</h2>
        <p className={subtle}>在每条选题的送审会话回复「同意 编号」或「跳过 编号」。当前风格为{d.style}。</p>
        {d.pending.length === 0 && <p className={subtle}>暂无待处理选题。</p>}
        <ul className="divide-y">{d.pending.map(p => <li key={p.code} className="space-y-1 py-3">
          <a className="font-medium hover:underline" href={p.url} target="_blank" rel="noreferrer">{p.title}</a>
          <p className={subtle}>{states[p.status] ?? p.status} · <code>{p.code}</code> · {p.approval_location ?? "原送审会话"}</p>
          {p.topic_id ? <Link className="text-sm underline underline-offset-4" to={"/team?topic="+p.topic_id}>查看所属项目协作</Link>
            : <LegacyProjectPicker code={p.code}/>}
          {p.error && <p className="text-sm text-destructive">{p.error}</p>}</li>)}</ul>
      </section>
      <SubscriptionSources feeds={d.feeds} stamp={stamp}/>
    </div>
    <details className={panel}><summary className="cursor-pointer font-semibold">写作风格 · {d.style}</summary>
      <ul className="space-y-2 text-sm">{Object.entries(d.style_modes).map(([mode, rule]) => <li key={mode}>{rule}</li>)}</ul>
      {d.style_pending && <p className={subtle}>{d.style_pending}的听记发言人待确认。</p>}
    </details>
    <section className={panel}><h2 className={heading}>可审稿件</h2>
      <ul className="divide-y">{d.packages.map(p => <li className="space-y-2 py-3" key={p.finished}>
        {p.drafts.wechat && <Link className="block max-w-sm" to={`/articles/${p.drafts.wechat}`}>
          <ArticleCover id={p.drafts.wechat} title={p.title} className="aspect-square rounded-md"/>
        </Link>}
        <p className="font-medium">{p.title}</p>
        <p className={subtle}>来源发布 {stamp(p.published)}{p.decided_at && " · 同意 " + stamp(p.decided_at)} · 入库 {stamp(p.finished)} · 制作 {Math.round(p.processing_seconds)} 秒 · {p.within_2h ? "来源发布后两小时内完成" : "超过来源发布后两小时"}</p>
        {p.notice_status && p.notice_status !== "sent" && <p className={subtle}>草稿已入库，Orca 成稿通知{p.notice_status === "pending" ? "待投递" : "待核验投递"} · {p.code}</p>}
        <div className="flex flex-wrap gap-x-5 gap-y-2">{Object.entries(p.drafts).map(([ed, id]) => <Link className="text-sm underline underline-offset-4" key={ed} to={`/articles/${id}`}>{editions[ed] ?? ed} #{id}</Link>)}</div>
      </li>)}</ul>{!d.packages.length && <p className={subtle}>这七天还没有完成的稿件。</p>}
    </section>
    <section className={panel}><div className="flex flex-wrap items-center justify-between gap-2"><h2 className={heading}>发布后表现</h2>
      <Button variant="outline" disabled={analysis.isPending} onClick={() => analysis.mutate()}>{analysis.isPending ? "复盘中…" : "查看 AI 复盘"}</Button></div>
      <p className={subtle}>近七天共发布 {published} 条，取得 24 小时指标 {observed} 条。<Link className="underline" to="/accounts">管理平台账号</Link></p>
      {groups.map(g => <p className="text-sm" key={JSON.stringify([g.platform,g.account_id,g.edition,g.style])}>{platformNames[g.platform] ?? g.platform} · 账号 #{g.account_id} · {g.style} · 回采 {g.observed}/{g.published} · 阅读 {g.views ?? "—"} · 喜欢 {g.likes ?? "—"} · 评论 {g.comments ?? "—"} · 分享 {g.shares ?? "—"}</p>)}
      <QueryError error={analysis.error}/>{analysis.data && <p role="status" className="whitespace-pre-wrap text-sm">{analysis.data.analysis}</p>}
    </section>
    <details className={panel}><summary className="cursor-pointer font-semibold">查看订阅原文（最近 {d.stories.length} 条）</summary>
      <ul className="divide-y">{d.stories.map(s => <li key={s.id} className="flex flex-wrap items-center justify-between gap-4 py-3">
        <div className="min-w-40 flex-1"><a href={s.url} target="_blank" rel="noreferrer" className="hover:underline">{s.title}</a><p className={subtle}>{s.source} · {stamp(s.published)}</p></div>
        <div className="shrink-0"><Button size="sm" variant="outline" onClick={() => void copyOffer(s.id)}>{offer?.id === s.id && offer.copied ? "已复制到剪贴板" : "复制送审请求"}</Button></div>
        {offer?.id === s.id && <div className="basis-full text-sm" role="status">{offer.copied ? "粘贴到当前 Orca 会话即可送审。" : <label>复制到当前 Orca 会话送审<input className="mt-2 w-full rounded border p-2" value={offer.text} readOnly onFocus={e => e.target.select()}/></label>}</div>}
      </li>)}</ul>
    </details>
  </section>
}

function LegacyProjectPicker({current,code}:{current?:number|null;code?:string}) {
  const cache = useQueryClient()
  const topics = useQuery({queryKey:["topics"],queryFn:api.topics})
  const [selected, select] = useState(current ? String(current) : "")
  const save = useMutation({mutationFn: () => request(
    (code ? "/news/legacy-proposals/"+encodeURIComponent(code)+"/claim" : "/news/legacy-project")+"?topic_id="+selected,
    {method:code ? "POST" : "PUT"}), onSuccess: () => cache.invalidateQueries({queryKey:["news-desk"]})})
  const id = code ? "legacy-project-"+code : "legacy-default-project"
  return <div className={code ? "space-y-2" : panel}>
    <label htmlFor={id}>{code ? "这条选题的所属项目" : "新送审选题的默认项目"}</label>
    <div className="flex flex-wrap items-center gap-2">
      <FieldSelect id={id} value={selected} onValueChange={select} placeholder="选择创作项目">
        {topics.data?.map(t=><SelectItem key={t.id} value={String(t.id)}>{t.name}</SelectItem>)}
      </FieldSelect>
      <Button variant="outline" size="sm" disabled={!selected || Number(selected)===current || save.isPending} onClick={()=>save.mutate()}>
        {code ? "确认选题归属" : "保存默认项目"}</Button>
    </div>
    <QueryError error={topics.error || save.error}/>{save.isSuccess && <p role="status">项目归属已保存。</p>}
  </div>
}
