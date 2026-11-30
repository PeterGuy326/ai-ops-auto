import type { Article } from "@/lib/api"

export function groupEditions(articles: Article[]) {
  const groups = new Map<string, Article[]>()
  for (const article of articles) {
    const pkg = article.extra?._tech_news?.package
    const key = pkg ? `topic:${article.topic_id}/package:${pkg}` : `article:${article.id}`
    const group = groups.get(key)
    if (group) group.push(article)
    else groups.set(key, [article])
  }
  return Array.from(groups.values(), group => {
    const lead = group.find(a => a.extra?._tech_news?.edition === "wechat") ?? group[0]
    return [lead, ...group.filter(a => a.id !== lead.id)]
  })
}
