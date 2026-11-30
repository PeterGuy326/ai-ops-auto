export const platformNames: Record<string, string> = {
  wechat_mp: "微信公众号", wechat_video: "微信视频号", zhihu: "知乎", xiaohongshu: "小红书",
  douyin: "抖音", toutiao: "今日头条", baijiahao: "百家号", sohuhao: "搜狐号",
  bilibili: "哔哩哔哩", kuaishou: "快手", youtube: "YouTube", tiktok: "TikTok", github_pages: "GitHub Pages",
}
export const statusNames: Record<string, string> = {
  draft: "草稿", ready: "已审核", scheduled: "已排程", publishing: "发布中",
  published: "已发布", failed: "发布失败", dead: "已终止",
}
export const typeNames: Record<string, string> = {
  long_article: "长文", image_text: "图文", video: "视频", audio: "音频",
}

export type ArticleLike = {
  id: number;
  status: string;
  publication_states?: string[];
  extra?: {
    _tech_news?: { package?: string };
    platform_archive?: { kind?: string; private?: boolean };
  } | null;
  assets?: { asset_type: string }[];
}

export function articleStatus(article: ArticleLike) {
  const archive = article.extra?.platform_archive
  if (archive?.private) return "仅自己可见"
  const states: Record<string, string> = { submitted: "平台已接收", public: "已公开", unconfirmed: "待人工核对",
    rejected: "平台拒绝", in_review: "平台审核中", draft: "平台草稿" }
  if (article.publication_states?.length) return article.publication_states.map(s => states[s] ?? s).join(" / ")
  if (article.status === "draft") return archive?.kind === "draft" ? "平台草稿" : "本地草稿"
  return statusNames[article.status] ?? article.status
}

export function hasCover(article: ArticleLike) {
  return Boolean(article.extra?._tech_news?.package || article.assets?.some(a => a.asset_type === "image"))
}

export function archiveTime(date?: string) {
  if (!date) return 0
  const iso = date.replace(/年|月/g, "-").replace("日", "").replace(" ", "T")
  return Date.parse(/[zZ]|[+-]\d{2}:\d{2}$/.test(iso) ? iso : iso + "+08:00") || 0
}
