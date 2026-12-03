import { useQuery } from "@tanstack/react-query"
import { request } from "@/lib/api"

const names: Record<string, string> = { materials: "素材库", corpus: "语料库", taste: "品味库" }
const sources: Record<string, string> = {
  baidu_pan: "百度网盘", feishu_reference: "基建素材助手", feishu: "飞书",
  dingtalk: "钉钉", wecom: "企微", ios: "iOS 分享",
  github: "GitHub", bilibili_export: "B 站导出", zhihu_export: "知乎导出", toutiao_export: "头条导出",
}

type Topic = { name: string; count: number }
type Author = {
  platform: string; author: string; count: number; file: string
  metrics: { patterns: Record<string, number>; median_paragraph_length: number | null; median_image_count: number | null }
}
type Recent = { id: string; title: string; source: string; occurred_at: string }
type Profile = {
  libraries: Record<string, { total: number; sources: { name: string; count: number; capture_steps: number[] }[] }>
  recent: Record<string, Recent[]>
  source_errors: Record<string, string>
  latest: {
    created_at: string; window: { since: string; until: string }
    voice: { metrics: { messages: number; median_chars: number | null; recurring_words: Record<string, number> } }
    taste: Author[]; directions: { topics: Topic[] }; source_errors: Record<string, string>
  } | null
  diff: { counts: Record<string, number>; new_topics: Topic[]; new_authors: Author[] } | null
}

export default function ProfilePage() {
  const profile = useQuery({ queryKey: ["personal-profile"], queryFn: () => request<Profile>("/profile") })
  if (profile.isError) return <p role="alert">{profile.error.message}</p>
  if (!profile.data) return <p role="status">正在读取个人画像</p>
  const data = profile.data
  const latest = data.latest
  return <div className="mx-auto max-w-5xl space-y-6">
    <h1 className="text-2xl font-semibold">个人画像</h1>
    <div className="grid gap-4 lg:grid-cols-3">
      {Object.entries(data.libraries).map(([name, lib]) => <section className="rounded-lg border p-4" key={name}>
        <h2 className="text-lg font-semibold">{names[name]} · {lib.total} 条</h2>
        {lib.sources.map(source => <p className="mt-2 text-sm" key={source.name}>
          {sources[source.name] ?? source.name} · {source.count} 条 · {source.capture_steps.join(" / ")} 步
        </p>)}
        {!!data.recent[name]?.length && <ul className="mt-3 space-y-2 text-sm">
          {data.recent[name].map(item => <li className="border-t pt-2" key={item.id}>
            <p className="break-words">{item.title}</p>
            <small>{sources[item.source] ?? item.source} · {new Date(item.occurred_at).toLocaleString()}</small>
          </li>)}
        </ul>}
      </section>)}
    </div>
    {Object.entries(data.source_errors).map(([source, error]) => <p role="alert" key={source}>{error}</p>)}
    <section className="space-y-3 rounded-lg border p-4">
      <h2 className="text-lg font-semibold">上次周蒸馏</h2>
      {!latest && <p>暂无结果</p>}
      {latest && <>
        <p>{new Date(latest.created_at).toLocaleString()} · 样本区间 {new Date(latest.window.since).toLocaleDateString()} 至 {new Date(latest.window.until).toLocaleDateString()}</p>
        {Object.entries(latest.source_errors).map(([source, error]) => <p key={source}>{error}</p>)}
        <p>语气样本 {latest.voice.metrics.messages} 条
          {latest.voice.metrics.median_chars !== null && <> · 每句中位 {latest.voice.metrics.median_chars} 字</>}
          {!!Object.keys(latest.voice.metrics.recurring_words).length && <> · 常用词 {Object.keys(latest.voice.metrics.recurring_words).join("、")}</>}
        </p>
        {data.diff && <p>较前一周 {Object.entries(data.diff.counts).map(([name, value]) =>
          `${names[name]} ${value > 0 ? "+" : ""}${value}`).join(" · ")}</p>}
        {!!data.diff?.new_topics.length && <p>新增关注话题 {data.diff.new_topics.map(topic => topic.name).join("、")}</p>}
        {!!data.diff?.new_authors.length && <p>新增收藏作者 {data.diff.new_authors.map(item => item.author).join("、")}</p>}
        {!!latest.taste.length && <>
          <h3 className="font-semibold">常收藏作者</h3>
          <ul className="space-y-2">{latest.taste.map(item => <li key={item.file}>
            {item.author} · {item.platform} · {item.count} 条
            {!!Object.keys(item.metrics.patterns).length && <> · 开篇 {Object.keys(item.metrics.patterns).join("、")}</>}
            {item.metrics.median_paragraph_length !== null && <> · 每段约 {item.metrics.median_paragraph_length} 字</>}
            {item.metrics.median_image_count !== null && <> · 每篇约 {item.metrics.median_image_count} 张图</>}
          </li>)}</ul>
        </>}
        {!!latest.directions.topics.length && <p>选题方向 {latest.directions.topics.map(topic => `${topic.name}（${topic.count}）`).join("、")}</p>}
      </>}
    </section>
  </div>
}
