// FastAPI client — 直连 /api/* 端点。
// Vite dev server 通过 vite.config.ts 的 proxy 把 /api/* 转发到 http://127.0.0.1:8000
//
// 与 P7-A 后端的 Topic API 契约：
//   GET    /topics                 -> Topic[]
//   POST   /topics                 -> Topic
//   PATCH  /topics/{id}            -> Topic
//   GET    /accounts?topic_id=X    -> Account[]
//   GET    /articles?topic_id=X    -> Article[]
//   POST   /accounts (body 含 topic_id)
//
// 失败必须显式抛给 React Query / 表单。控制台绝不能用 mock 数据伪造一次成功写入，
// 否则运营人员会误以为任务已经落库或发布。

const BASE = import.meta.env.VITE_API_BASE ?? "/admin/api"
let csrf = ""
let pendingSession: Promise<boolean> | undefined

async function openSession(key?: string): Promise<boolean> {
  let response = await fetch("/admin/session", key === undefined ? {} : {
    method: "POST", headers: { "X-API-Key": key },
  })
  if (response.status === 401 && key === undefined &&
      ["127.0.0.1", "localhost", "[::1]"].includes(window.location.hostname)) {
    response = await fetch("/admin/session/local", { method: "POST", mode: "same-origin" })
    if ([403, 404, 405].includes(response.status)) return false
  }
  if (response.status === 401) return false
  if (!response.ok) throw new Error(`无法连接管理服务（${response.status}）`)
  csrf = (await response.json()).csrf
  return true
}

export function adminSession(key?: string): Promise<boolean> {
  if (key !== undefined) return openSession(key)
  return pendingSession ??= openSession().finally(() => { pendingSession = undefined })
}

async function requestResponse(path: string, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers)
  if (init?.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json")
  const send = () => {
    if (csrf && init?.method && init.method !== "GET") headers.set("X-CSRF-Token", csrf)
    return fetch(`${BASE}${path}`, { ...init, headers })
  }
  let res = await send()
  // Only retry when the admin authentication dependency rejected the call before execution.
  if ((res.status === 401 || res.status === 403) && res.headers.has("X-Admin-Session") &&
      await adminSession()) res = await send()
  if (!res.ok) {
    if (res.status === 401) window.dispatchEvent(new Event("admin-login-required"))
    const error = await res.json().catch(() => ({}))
    throw new Error(typeof error.detail === "string" ? error.detail : `请求失败（${res.status}）`)
  }
  return res
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await requestResponse(path, init)).json() as Promise<T>
}

export type TopicCategory = "tech" | "exam" | "sports" | "lifestyle"

export type Topic = {
  id: number;
  name: string;
  keywords: string[];
  heat_score: number;
  created_at: string;
  // P7-A 扩展字段（后端可能尚未返回，列表/详情页面会容错处理）
  category?: TopicCategory | string | null;
  target_platforms?: string[];
  account_count?: number;
  article_count?: number;
};

export type TopicCreate = {
  name: string;
  category: TopicCategory | string;
  keywords: string[];
  target_platforms: string[];
};

export type TopicUpdate = {
  name?: string;
  category?: TopicCategory | string;
  keywords?: string[];
  target_platforms?: string[];
};

export type Article = {
  id: number;
  topic_id: number;
  title: string;
  content_type: string;
  status: string;
  target_platforms: string[];
  scheduled_at: string | null;
  created_at: string;
  updated_at: string;
  extra: {
    _tech_news?: { package?: string; edition?: string; source_url?: string; github_target?: string };
    platform_archive?: { account: string; kind: string; url?: string; creator_url?: string; wx_id?: string; private?: boolean; summary?: string; date?: string };
    // 流水线稿的内容路线审核结果；stale 由前端按 line_hash 判断显示
    series?: string[];
    project_news?: boolean;
    candidate_angle?: { source_url?: string };
    editorial_review?: { conforms: boolean; column: string; hands_on: string; reason: string; fix: string | null; line_hash: string; reviewed_at: string };
  };
  publication_links?: { platform: string; url: string }[];
  publication_states?: string[];
  assets: { id: number; asset_type: string; local_path: string; meta?: { role?: string; name?: string } }[];
};

export type ArticleDetail = Article & {
  body: string;
  updated_at: string;
}

export type VoiceSource = { file: string; characters: number; content_sha256: string; examples?: { rule: string; quote: string; before?: string; article_id?: number; revision?: string }[] }
export type VoiceSample = { name: string; body: string }
export type VoiceEdit = { article_id: number; revision: string; title: string; before: string; after: string; source: VoiceSource }
export type VoiceCandidate = { id: string; rule: string; examples: VoiceEdit[] }
export type TrialChoice = "A" | "B" | "neither"
export type ProjectPlan = {id:number; article_id:number; title:string; state:string; planned_for:string; account_ids:number[]}
export type WritingVoice = { version: string; name: string; rules: string; sources: VoiceSource[] }
type Manuscript = { title: string; body: string }
export type EditionPlatform = "zhihu" | "toutiao" | "wechat_mp"
export const editionNames: Record<EditionPlatform,string> = {wechat_mp: "公众号", zhihu: "知乎", toutiao: "头条"}
export type Editorial = {
  rendered_from?: number
  renders?: Record<string, { article_id: number; asset_id: number; duration: number }>
  media_kind?: "video" | "podcast" | "blog"
  media_editions?: Record<string, Partial<Record<"video" | "podcast" | "blog", number>>>
  approval_issue?: string
  archive_body?: string
  images?: { source: number; copy: number }[]
  updated_at: string
  proposal?: { source: Manuscript; body: string; voice: string | null; diff: string[]; author?: string } | null
  revisions?: Record<string, Manuscript & { voice: string; source: Manuscript }>
  final?: string
  editions?: Record<string, Partial<Record<EditionPlatform, number>>>
  parent?: { id: number; revision: string; voice: string | null }
}

export function post<T>(path: string, data: unknown) {
  return request<T>(path, { method: "POST", body: JSON.stringify(data) })
}

export function coverUrl(id: number) {
  return `${BASE}/articles/${id}/cover`
}

export function presenterVideoUrl(id: number) {
  return `${BASE}/articles/${id}/presenter/video`
}

export type PresenterStatus = { available: boolean; ready: boolean }

export function draftDownload(id: number) {
  return `${BASE}/articles/${id}/download`
}

export function assetUrl(articleId: number, assetId: number) {
  return `${BASE}/articles/${articleId}/assets/${assetId}`
}

export type Account = {
  id: number;
  platform: string;
  nickname: string;
  profile?: {platform_identifier?: string; external_account_id?: string};
  health: string;
  daily_quota: number;
  last_publish_at: string | null;
  last_health_check_at?: string | null;
  created_at: string;
  topic_id?: number | null;
};

export type AccountCreate = {
  platform_identifier?: string;
  platform: string;
  nickname: string;
  topic_id: number;
  daily_quota?: number;
};

export type Job = {
  title: string; visibility: string; needs_review: boolean; backfill: boolean;
  id: number;
  article_id: number;
  account_id: number;
  platform: string;
  status: string;
  attempts: number;
  platform_post_id: string | null;
  platform_url: string | null;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  topic_id?: number | null;
};

export type Observation = { visibility: string; evidence: string; post_id: string | null; url: string | null }
export type WorkCounts = { views: number; comments: number | null; likes: number | null; shares: number | null }
export type JobEvidence = {
  visibility: string; account_id: number; platform: string; post_id: string | null; url: string | null;
  receipt_stage?: string; error: string | null; outcome_uncertain: boolean; started_at: string | null; finished_at: string | null;
  windows: { seconds: number; status: string; source?:string; publisher?:string; due_at?:string; collected_at?:string; reason: string | null; counts: WorkCounts | null }[];
  observed_metrics: (WorkCounts & { id:number; collected_at:string; source:string; post_id:string|null; evidence:string|null; period:string|null })[];
  observations: (Observation & {id: number; checked_at: string})[];
}
type ComparisonWork = { job: number; article: number; title: string; post_id: string }
export type JobComparison = { topic_id: number; seconds: number; options: ComparisonWork[];
  reason?: string; hypothesis?: string; digest?: string; entries?: (ComparisonWork & {
    platform: string; account_id: number; platform_url: string | null; source: string; publisher: string;
    metric_id: number; collected_at: string
  } & WorkCounts)[] }

// ---------- Topics ----------

async function listTopics(): Promise<Topic[]> {
  return request<Topic[]>("/topics")
}

async function getTopic(id: number): Promise<Topic> {
  // 后端目前没有 GET /topics/{id}，先从 list 里挑；后端补了之后改回 request
  // TODO[P7-A-WIRE]: 改为 `return request<Topic>(/topics/${id})`
  const all = await listTopics()
  const t = all.find((x) => x.id === id)
  if (!t) throw new Error(`topic ${id} 不存在`)
  return t
}

async function createTopic(data: TopicCreate): Promise<Topic> {
  return request<Topic>("/topics", {
    method: "POST",
    body: JSON.stringify(data),
  })
}

async function updateTopic(id: number, data: TopicUpdate): Promise<Topic> {
  return request<Topic>(`/topics/${id}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  })
}

// ---------- Accounts ----------

async function listAccounts(topicId?: number | null): Promise<Account[]> {
  const qs = topicId ? `?topic_id=${topicId}` : ""
  return request<Account[]>(`/accounts${qs}`)
}

async function createAccount(data: AccountCreate): Promise<Account> {
  return request<Account>("/accounts", {
    method: "POST",
    body: JSON.stringify(data),
  })
}

// ---------- Articles ----------

async function listArticles(topicId?: number | null): Promise<Article[]> {
  const qs = new URLSearchParams({ limit: "100" })
  if (topicId != null) qs.set("topic_id", String(topicId))
  const articles: Article[] = []
  for (;;) {
    const page = await request<Article[]>(`/articles?${qs}`)
    articles.push(...page)
    if (page.length < 100) return articles
    qs.set("before_id", String(page[page.length - 1].id))
  }
}

// ---------- Jobs ----------

async function listJobs(topicId?: number | null): Promise<Job[]> {
  const qs = new URLSearchParams({limit: "100"})
  if (topicId != null) qs.set("topic_id", String(topicId))
  const jobs: Job[] = []
  for (;;) {
    qs.set("offset", String(jobs.length))
    const page = await request<Job[]>("/jobs?" + qs)
    jobs.push(...page)
    if (page.length < 100) return jobs
  }
}

type NewsSource = { name: string; url: string; enabled: boolean }

export type NewsCandidate = {
  id: string; title: string; source: string; url: string; summary: string; created: string
  status: "pending" | "approved" | "skipped"; decided_at: string | null; topic_id: number
  matches: string[]; handoffs: Record<string,string>; draft_id: number | null; offered_at: string | null; draft_requested: boolean
  recommended?: boolean; priority?: number; selection: {eligible: boolean; series: string[]; reason: string} | null
}
export type NewsRules = { criteria: string; keywords: string[] }
export type NewsBinding = { group: string; roles: Record<string,string>; recipient: string; repository: string }
export type NewsPolicy = { mode: "guided" | "pinned" | "autonomous"; candidate_id: string | null; automation_id: string | null }
export type NewsRun = { at?: string; status?: string; message?: string }
export type SeriesStats = {
  published_total: number
  series: { id: string; name: string; target: number; actual: number; gap: number; published: number; drafts: number }[]
}
export type ProjectNewsDesk = {
  topic_id: number; feeds: NewsDesk["feeds"]; candidates: NewsCandidate[]; rules: NewsRules; binding: NewsBinding; collaboration_enabled: boolean
  policy: NewsPolicy; poll: NewsRun; run: NewsRun
}

export type NewsDesk = {
  default_project?: number | null;
  start: string; end: string; timezone: string; style: string; style_modes: Record<string, string>; style_pending: string | null; bound_chat: string | null; notification_bot?: string | null;
  story_count: number; accounts: Record<string, number>;
  feeds: (NewsSource & { count: number; last_check: string | null; last_error: string | null })[];
  stories: { id: string; source: string; title: string; url: string; published: string }[];
  pending: { code: string; title: string; status: string; url: string; error: string | null; topic_id?: number | null; approval_location?: string }[];
  packages: { title: string; finished: string; started: string; published: string; decided_at: string | null;
    notice_status?: string | null; code?: string | null; within_2h: boolean; processing_seconds: number; drafts: Record<string, number> }[];
  performance: { groups: { platform: string; account_id: number; edition: string; style: string; published: number;
    observed: number; views: number | null; likes: number | null; shares: number | null; comments: number | null }[] };
}

export type NewsTeam = {
  team: { name: string; topic_id: number; synced_at: string; members: { name: string; role: string; paused: boolean }[] } | null;
  items: { code: string; title: string; source: string; url: string; created: string; status: string;
    card_number?: number | null; github_target?: string | null; brief: string | null; research: Record<string, string>; drafts: Record<string, number> }[];
};

export type GitHubAccount = {
  topic_id: number; login: string; profile_url: string; followers: number; public_repos: number;
  profile_readme: boolean | null; pages_url: string | null; synced_at: string;
  repo: { name: string; html_url: string; stargazers_count: number; forks_count: number };
  views: { count: number; uniques: number } | null; clones: { count: number; uniques: number } | null;
  daily?: { date: string; views: number | null; clones: number | null }[];
  open_work: { number: number; title: string; url: string; kind: string }[] | null;
  errors: Record<string, string>;
};

export type EditorialVerdict = {
  conforms: boolean; column: "实测" | "商业拆解" | "快讯" | "不符合路线";
  hands_on: string; reason: string; fix: string | null;
  line_hash: string; reviewed_at: string; article_ids: number[];
}

export type EditorialLine = {
  line: string; line_hash: string; line_file: string;
  packages: { package: string; article_ids: number[]; title: string; created_at: string;
    verdict: EditorialVerdict | null; stale: boolean }[];
}

export const api = {
  presenterStatus: (id: number) => request<PresenterStatus>(`/articles/${id}/presenter/status`),
  renderPresenter: (id: number) => request<PresenterStatus>(`/articles/${id}/presenter`, { method: "POST" }),
  newsLoginOptions: () => request<Record<string, { method: "browser" | "official" | "configured"; metrics: boolean; reviewed_delivery: "draft" | "submit" | null }>>("/news/login-options"),
  newsDesk: () => request<NewsDesk>("/news/desk"),
  projectNews: (id: number) => request<ProjectNewsDesk>(`/news/desk?topic_id=${id}`),
  scanProjectNews: (id: number) => post<{errors: Record<string,string>; found: number; inserted: number}>(`/news/scan?topic_id=${id}`, {}),
  addNewsSource: (source: Pick<NewsSource, "name" | "url">, id?: number) =>
    post<NewsSource>("/news/sources" + (id ? `?topic_id=${id}` : ""), source),
  setNewsSourceEnabled: (source: Pick<NewsSource, "name" | "enabled">, id?: number) =>
    request<NewsSource>("/news/sources" + (id ? `?topic_id=${id}` : ""), { method: "PATCH", body: JSON.stringify(source) }),
  addNewsCandidate: (id: number, candidate: {title:string;summary:string;url:string}) =>
    post<NewsCandidate>(`/news/candidates?topic_id=${id}`, candidate),
  decideNewsCandidate: (id:number, code:string, status:NewsCandidate["status"], requestDraft = false) =>
    request<NewsCandidate>(`/news/candidates/${encodeURIComponent(code)}?topic_id=${id}`, {method:"PATCH",body:JSON.stringify({status,request_draft:requestDraft})}),
  quickNewsDraft: (id:number, code:string) =>
    post<{article_id:number}>(`/news/candidates/${encodeURIComponent(code)}/quick-draft?topic_id=${id}`, {}),
  saveNewsPolicy: (id:number, policy:NewsPolicy) =>
    request<NewsPolicy>(`/news/project-policy?topic_id=${id}`, {method:"PUT",body:JSON.stringify(policy)}),
  newsAutomation: (id:number) => request<{
    state: "unbound" | "disabled" | "enabled" | "unavailable"; agent?: string; schedule?: string
    last?: number | string; last_status?: string; overdue?: boolean; workspace?: string; poll: NewsRun; run: NewsRun
  }>(`/news/automation?topic_id=${id}`),
  series: (id:number) => request<SeriesStats>(`/news/series?topic_id=${id}`),
  saveSeries: (topic:number,id:number,tags:string[]) =>
    request<{tags:string[]}>(`/news/series/${id}?topic_id=${topic}`,{method:"PUT",body:JSON.stringify({tags})}),
  saveNewsRules: (id:number, rules:NewsRules) =>
    request<NewsRules>(`/news/candidate-rules?topic_id=${id}`, {method:"PUT",body:JSON.stringify(rules)}),
  newsCollaboration: (id:number) => request<{enabled:boolean}>(`/news/project-binding?topic_id=${id}`),
  saveNewsBinding: (id:number, binding:NewsBinding) =>
    request<NewsBinding>(`/news/project-binding?topic_id=${id}`, {method:"PUT",body:JSON.stringify(binding)}),
  syncProjectHandoffs: (id:number) => post<ProjectNewsDesk>(`/news/team/sync?topic_id=${id}`, {}),
  projectTeam: (id:number) => request<NewsTeam>(`/news/team?topic_id=${id}`),
  projectGithub: (id:number) => request<GitHubAccount|null>(`/news/github?topic_id=${id}`),
  syncProjectGithub: (id:number) => post<GitHubAccount>(`/news/github/sync?topic_id=${id}`, {}),
  previewOldNews: (id:number) => request<{exists:boolean;sources:number;stories:number;owner:number|null;feeds:{name:string;enabled:boolean}[]}>(`/news/legacy-subscriptions?topic_id=${id}`),
  claimOldNews: (id:number) => post<{topic_id:number;imported:boolean}>(`/news/legacy-subscriptions/claim?topic_id=${id}`, {}),
  newsTeam: () => request<NewsTeam>("/news/team"),
  editorialLine: () => request<EditorialLine>("/news/editorial-line"),
  saveEditorialLine: (line: string) => request<EditorialLine & { saved_line_hash: string }>("/news/editorial-line", { method: "POST", body: JSON.stringify({ line }) }),
  reviewEditorialLine: () => request<{ line_hash: string; reviewed: (EditorialVerdict & { package: string })[]; skipped: unknown[]; failed: { package: string; error: string }[] }>("/news/editorial-line/review", { method: "POST" }),
  githubAccount: () => request<GitHubAccount | null>("/news/github"),
  syncGithub: () => request<GitHubAccount>("/news/github/sync", { method: "POST" }),
  syncTeam: () => request<NewsTeam>("/news/team/sync", { method: "POST" }),
  scanNews: () => request<{ errors: Record<string, string> }>("/news/scan", { method: "POST" }),
  analyzeNews: () => request<{ analysis: string }>("/news/analysis", { method: "POST" }),
  health: () => request<{ ok: boolean }>("/health"),
  topics: listTopics,
  getTopic,
  createTopic,
  updateTopic,
  heatRank: (limit = 10) => request<Topic[]>(`/topics/heat-rank?limit=${limit}`),
  accounts: (topicId?: number | null) => listAccounts(topicId),
  createAccount,
  deleteAccount: (id: number) => request<{ok: boolean; deleted: number}>(`/accounts/${id}`, {method: "DELETE"}),
  loginAccount: async (id: number) => {
    const result = await request<{ok: boolean; error: string | null}>(`/accounts/${id}/login`, {method: "POST"})
    if (!result.ok) throw new Error(result.error ?? "登录未成功")
    return id
  },
  checkAccounts: (topic?: number | null) => request<{count: number; total?: number; results: Record<string, Account["health"]>}>("/accounts/health-check" + (topic ? "?topic_id=" + topic : ""), {method: "POST"}),
  articles: (topicId?: number | null) => listArticles(topicId),
  openPlatformDraft: (id: number) => request<{ opened: boolean }>(`/articles/${id}/platform-draft`, { method: "POST" }),
  article: (id: number) => request<ArticleDetail>(`/articles/${id}`),
  createManuscript: (topic_id: number, title: string, body: string) =>
    post<ArticleDetail>("/articles", { topic_id, title, body, content_type: "long_article" }),
  unassigned: () => request<Record<"voices" | "accounts", {id: string | number; name: string}[]>>("/topics/unassigned"),
  claim: (topic: number, kind: string, id: string | number) => post("/topics/" + topic + "/claim/" + kind + "/" + id, {}),
  voices: (topic: number) => request<WritingVoice[]>("/news/writing-voices?topic_id=" + topic),
  localVoiceFiles: (topic: number, path: string) =>
    post<{ samples: VoiceSample[]; issues: string[] }>(`/topics/${topic}/voice-studio/local-files`, {path}),
  analyzeWithCodex: (topic: number, samples: VoiceSample[]) =>
    post<Pick<WritingVoice, "rules" | "sources">>(`/topics/${topic}/voice-studio/analyze`, {samples}),
  voiceTrial: (topic: number, data: { body: string; rules: string; baseline: string | null; sources: VoiceSource[]; samples: VoiceSample[] }) =>
    post<{ id: string; bodies: string[] }>(`/topics/${topic}/voice-studio/trials`, data),
  revealTrial: (topic: number, id: string, choice: TrialChoice) =>
    post<{ choice: TrialChoice; variants: { label: string; version: string | null; body: string; diff: string[] }[] }>(`/topics/${topic}/voice-studio/trials/${id}/reveal`, {choice}),
  recurringEdits: (topic: number) =>
    request<{ candidates: VoiceCandidate[]; facts: VoiceEdit[]; unpaired: number }>(`/topics/${topic}/voice-studio/edits`),
  ignoreVoiceRule: (topic: number, id: string) =>
    post<{ ignored: string }>(`/topics/${topic}/voice-studio/edits/${id}/ignore`, {}),
  analyzeVoice: (samples: { name: string; body: string }[], archive_ids: number[], topic: number) =>
    post<Pick<WritingVoice, "rules" | "sources">>("/news/writing-voices/analyze?topic_id=" + topic, { samples, archive_ids }),
  saveArchiveBody: (id: number, updated_at: string, body: string) =>
    request<{saved: boolean}>(`/articles/${id}/editorial/archive-body`, { method: "PUT", body: JSON.stringify({ updated_at, body }) }),
  saveVoice: (voice: Omit<WritingVoice, "version">, topic: number) => post<WritingVoice>("/news/writing-voices?topic_id=" + topic, voice),
  editorial: (id: number) => request<Editorial>(`/articles/${id}/editorial`),
  projectPlans: (id: number) => request<ProjectPlan[]>("/topics/"+id+"/publication-plans"),
  editionApprovals: (id: number) => request<{id: string; state: string; plan_id: string}[]>(`/articles/${id}/editorial/approvals`),
  polish: (id: number, updated_at: string, voice: string) =>
    post<Editorial>(`/articles/${id}/editorial/polish`, { updated_at, voice }),
  finalize: (id: number, updated_at: string, title: string, body: string, voice?: string | null) =>
    post<Editorial>(`/articles/${id}/editorial/finalize`, { updated_at, title, body, voice }),
  uploadImage: (id: number, updated_at: string, file: File) => {
    const form = new FormData(); form.append("file", file); form.append("updated_at", updated_at)
    return request<Editorial>(`/articles/${id}/editorial/source-images`, {method:"POST",body:form})
  },
  editions: (id: number, updated_at: string, platforms: EditionPlatform[]) =>
    post<Editorial>(`/articles/${id}/editorial/editions`, { updated_at, platforms }),
  selectImages: (id: number, updated_at: string, asset_ids: number[]) =>
    request<Editorial>(`/articles/${id}/editorial/images`, { method: "PUT", body: JSON.stringify({ updated_at, asset_ids }) }),
  saveDraft: (id: number, edit: Pick<ArticleDetail, "title" | "body" | "updated_at">) =>
    request<ArticleDetail>(`/articles/${id}`, { method: "PATCH", body: JSON.stringify(edit) }),
  exports: (topic: number) => request<{id:number; article_id:number; account_id:number; title:string; created_at:string; version:string}[]>("/topics/"+topic+"/exports"),
  exportEdition: async (article: ArticleDetail, account: number) => {
    const res = await requestResponse("/articles/"+article.id+"/exports/"+account+"?version="+encodeURIComponent(article.updated_at), {method:"POST"})
    const url=URL.createObjectURL(await res.blob())
    const link=document.createElement("a")
    link.href=url; link.download=article.title+".zip"; link.click()
    setTimeout(()=>URL.revokeObjectURL(url),60000)
  },
  jobs: (topicId?: number | null) => listJobs(topicId),
  jobEvidence: (id: number) => request<JobEvidence>(`/jobs/${id}/evidence`),
  jobComparison: (id: number, seconds: number, reference?: number) =>
    request<JobComparison>(`/jobs/${id}/comparison?seconds=${seconds}` + (reference ? `&reference=${reference}` : "")),
  saveComparisonCandidate: (id: number, seconds: number, reference: number, digest: string) =>
    post<Pick<NewsCandidate, "id" | "topic_id" | "status">>(`/jobs/${id}/comparison/candidate`, {seconds, reference, digest}),
  observe: (id: number, data: Observation) => post<{id: number}>(`/jobs/${id}/observations`, data),
  runJob: (id: number) => request(`/jobs/${id}/run`, { method: "POST" }),
  collectMetrics: (id: number) => request<{skipped?:boolean;reason?:string}>(`/jobs/${id}/collect`, { method: "POST" }),
};
