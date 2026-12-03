import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"
import { api } from "@/lib/api"

const linkStyle = "text-sm font-medium underline underline-offset-4"

export function GitHubAccountPanel({ topicId }: { topicId?: number | null }) {
  const client = useQueryClient()
  const query = useQuery({ queryKey: ["github-account",topicId], queryFn: () => topicId ? api.projectGithub(topicId) : api.githubAccount() })
  const sync = useMutation({ mutationFn: () => topicId ? api.syncProjectGithub(topicId) : api.syncGithub(), onSuccess: data => client.setQueryData(["github-account",topicId], data) })
  const account = query.data
  if (!account) return <QueryError error={query.error}/>
  if (topicId && topicId !== account.topic_id) return null
  const repo = account.repo
  return <section aria-label="GitHub 账号运营" className="space-y-4 rounded-xl border bg-card p-5">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="text-lg font-semibold">GitHub 账号运营</h2>
        <a href={account.profile_url} target="_blank" rel="noreferrer" className={linkStyle}>@{account.login}</a>
        <span className="ml-3 text-sm text-muted-foreground">{account.followers} 位关注者 · {account.public_repos} 个公开仓库</span>
      </div>
      <Button variant="outline" disabled={sync.isPending} onClick={() => sync.mutate()}>{sync.isPending ? "同步中…" : "同步 GitHub 数据"}</Button>
    </header>
    <QueryError error={sync.error || query.error}/>
    <div className="flex flex-wrap gap-4">
      <a className={linkStyle} href={repo.html_url} target="_blank" rel="noreferrer">{repo.name}</a>
      <span className="text-sm text-muted-foreground">{repo.stargazers_count} Stars · {repo.forks_count} Forks</span>
      {account.pages_url && <a className={linkStyle} href={account.pages_url} target="_blank" rel="noreferrer">GitHub Pages 博客</a>}
    </div>
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {([["仓库访问次数", account.views?.count], ["独立访客", account.views?.uniques], ["克隆次数", account.clones?.count], ["独立克隆者", account.clones?.uniques]] as const).map(([label, value]) =>
        <div className="rounded-lg bg-muted/50 p-3" key={label}><dt className="text-xs text-muted-foreground">{label}</dt><dd className="mt-1 font-semibold tabular-nums">{value ?? "未取得"}</dd></div>)}
    </dl>
    <p className="text-xs text-muted-foreground">GitHub 近 14 天仓库流量 · 同步于 {new Date(account.synced_at).toLocaleString("zh-CN")}</p>
    {account.daily && <details><summary className="cursor-pointer text-sm font-medium">最近 7 个完整 UTC 日</summary>
      <table className="mt-2 text-left text-sm tabular-nums">
        <thead><tr><th className="pr-6">日期</th><th className="pr-6">访问次数</th><th>克隆次数</th></tr></thead>
        <tbody>{account.daily.map(row => <tr key={row.date}><td className="pr-6">{row.date}</td><td>{row.views ?? "—"}</td><td>{row.clones ?? "—"}</td></tr>)}</tbody>
      </table><p className="mt-2 text-xs text-muted-foreground">— 表示接口未提供当天的记录。</p>
    </details>}
    {account.profile_readme === false && <p className="text-sm">当前账号尚无个人主页 README。</p>}
    {account.open_work && <details><summary className="cursor-pointer text-sm font-medium">最近待处理的 Issue / PR（{account.open_work.length}）</summary>
      {account.open_work.length ? <ul className="space-y-1 pt-2">{account.open_work.map(w => <li key={w.number}><a className={linkStyle} href={w.url} target="_blank" rel="noreferrer">{w.kind} #{w.number} · {w.title}</a></li>)}</ul> : <p className="pt-2 text-sm">当前主项目没有开放的 Issue 或 PR。</p>}
    </details>}
    {Object.entries(account.errors).map(([field, error]) => <p key={field} className="text-sm text-muted-foreground">{({views:"访问量",clones:"克隆量",pages:"博客",profile_files:"个人主页",open_work:"Issue / PR"} as Record<string,string>)[field]} · {error}</p>)}
  </section>
}
