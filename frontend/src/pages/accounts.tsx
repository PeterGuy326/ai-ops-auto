import { useEffect, useRef, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Activity, BookOpen, ChevronRight, CirclePlay, ExternalLink, FileText, GitFork, MessageCircle, Plus, ShieldCheck, Trash2, Video } from "lucide-react"
import { GitHubAccountPanel } from "@/components/github-account"
import { CreateAccountForm } from "@/components/accounts/create-account-form"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "@/components/ui/dialog"
import { QueryError } from "@/components/query-error"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { api, type Account } from "@/lib/api"
import { creatorChannel } from "@/lib/creator-channels"
import { platformNames } from "@/lib/article-labels"
import { localTime } from "@/lib/publication-labels"

const labels:Record<string,string> = {healthy:"已验证",unknown:"待验证",degraded:"受限",banned:"已封禁",expired:"登录过期"}
const quick = ["wechat_mp","zhihu","xiaohongshu","wechat_video"]
const platforms = [...quick,...Object.keys(platformNames).filter(p=>!quick.includes(p))]
type ConnectionDialog = { platform: string; registeredId?: number }

function accountIdentity(account: Account) {
  const identifier = account.profile?.platform_identifier || account.profile?.external_account_id
  return [platformNames[account.platform] ?? account.platform, identifier, `#${account.id}`].filter(Boolean).join(" · ")
}
function Symbol({platform}:{platform:string}) {
  const Icon = platform==="wechat_mp" ? MessageCircle : platform==="github_pages" ? GitFork : platform==="xiaohongshu" ? BookOpen : platform==="wechat_video" ? Video : ["douyin","youtube","bilibili","kuaishou","tiktok"].includes(platform) ? CirclePlay : FileText
  return <span className={"channel-symbol "+platform}><Icon/></span>
}
export default function Accounts(){
  const {topicId} = useTopicFilter()
  const client = useQueryClient()
  const accounts = useQuery({queryKey:["accounts",{topic_id:topicId}],queryFn:()=>api.accounts(topicId)})
  const topics = useQuery({queryKey:["topics"],queryFn:api.topics})
  const options = useQuery({queryKey:["news-login-options"],queryFn:api.newsLoginOptions})
  const [feedback, setFeedback] = useState("账号状态以上次检查结果为准")
  const [deleteTarget, setDeleteTarget] = useState<Account | null>(null)
  const deleteTrigger = useRef<HTMLButtonElement | null>(null)
  const listHeading = useRef<HTMLHeadingElement>(null)
  function refresh(...related: (string | number)[][]) {
    const keys = [["accounts"], ["news-desk"], ...related]
    return Promise.all(keys.map(queryKey => client.invalidateQueries({queryKey})))
  }
  const probe = useMutation({
    mutationFn: () => api.checkAccounts(topicId),
    onSuccess: result => {
      const states = Object.values(result.results)
      const verified = states.filter(state => state === "healthy").length
      const unknown = states.filter(state => state === "unknown").length
      const attention = states.length - verified - unknown
      const skipped = (result.total ?? result.count) - result.count
      const summary = [`已验证 ${verified} 个`]
      if (attention) summary.push(`状态异常 ${attention} 个`)
      if (unknown) summary.push(`无法确认 ${unknown} 个`)
      if (skipped > 0) summary.push(`未检查 ${skipped} 个`)
      setFeedback(summary.join(" · "))
      return refresh()
    },
  })
  const login = useMutation({
    mutationFn: api.loginAccount,
    onSuccess: id => {
      setFeedback(`账号 #${id} 已通过登录验证`)
      return refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (account: Account) => api.deleteAccount(account.id),
    onSuccess: ({deleted}, account) => {
      client.setQueriesData<Account[]>({queryKey: ["accounts"]}, cached => cached?.filter(row => row.id !== deleted))
      setFeedback(`已删除「${account.nickname}」（#${deleted}）`)
      setDeleteTarget(null)
      const related = account.topic_id
        ? [["topic", account.topic_id], [`/topics/${account.topic_id}/agent-connections`, "wechat-accounts"]]
        : [["unassigned"]]
      return refresh(["topics"], ...related)
    },
    onError: () => { void client.invalidateQueries({queryKey: ["accounts"]}) },
  })
  const busy = probe.isPending || login.isPending || remove.isPending
  const [connection, setConnection] = useState<ConnectionDialog | null>(null)
  const platform = connection?.platform ?? ""
  const registeredId = connection?.registeredId
  const nextStepLink = useRef<HTMLAnchorElement>(null)
  useEffect(() => {
    if (registeredId !== undefined) nextStepLink.current?.focus()
  }, [registeredId])
  const [verifyOnly,filter] = useState(false)
  const project = topics.data?.find(t=>t.id===topicId)?.name ?? "全部项目"
  const rows = accounts.data ?? []
  const method = (p:string)=>options.data?.[p]?.method
  const officialChannel = (p: string) => method(p) === "official" ? creatorChannel(p) : undefined
  const registrationOnly = (a: Account) => a.health === "unknown" && !!officialChannel(a.platform)
  const attention = rows.filter(a => a.health !== "healthy" && !registrationOnly(a))
  function capability(p: string) {
    const delivery = options.data?.[p]?.reviewed_delivery
    if (delivery === "draft") return "保存平台草稿"
    if (delivery === "submit") return "审核后排程提交"
    return officialChannel(p) ? "手动上传素材" : "本地素材交付"
  }
  function connect(p = "") { setConnection({platform: p}) }
  function accountCreated(id: number) {
    setFeedback(`${platformNames[platform] ?? platform}账号 #${id} 已登记`)
    const next = officialChannel(platform) ? {platform, registeredId: id} : null
    setConnection(current => current === connection ? next : current)
    if (method(platform) === "browser") login.mutate(id)
  }
  function openDeleteDialog(account: Account, trigger: HTMLButtonElement) {
    deleteTrigger.current = trigger
    remove.reset()
    setDeleteTarget(account)
  }
  function choice(p:string,compact=false){
    return <button key={p} className={"platform-choice "+(compact?"compact":"")} onClick={()=>connect(p)}><Symbol platform={p}/><span><strong>{platformNames[p]}</strong><small>{method(p)==="browser"?"本机登录":officialChannel(p)?"官方创作台":method(p)==="configured"?"验证已配置凭证":"登记账号"}</small></span><ChevronRight/></button>
  }
  function accountAction(account: Account) {
    const channel = officialChannel(account.platform)
    if (channel) return <a className="link-button" href={channel.url} title={`打开${channel.entry}`} target="_blank" rel="noopener noreferrer">
      去{channel.name}登录<ExternalLink aria-hidden="true" size={14}/>
    </a>
    const loginMethod = method(account.platform)
    if (loginMethod === "browser" || loginMethod === "configured") {
      return <button className="link-button" disabled={busy} onClick={() => login.mutate(account.id)}>
        {loginMethod === "browser" ? "验证或登录" : "验证凭证"}
      </button>
    }
    return <small className="meta">{options.isPending ? "正在读取登录方式…" : options.isError ? "登录方式暂不可用" : "待配置通道"}</small>
  }
  const channel = creatorChannel(platform)
  const selectedMethod = method(platform)
  let connectHint = channel?.auth ?? "登记平台账号及其所属项目。"
  if (selectedMethod === "browser") connectHint = "登记后会打开本机登录窗口，请用目标账号按平台提示登录。"
  if (selectedMethod === "configured") connectHint = "登记后可以在账号列表验证工作台已配置的凭证。"
  return <><div className="page-heading"><div><h1>账号管理</h1><p className="subtitle">{project} · 平台授权与账号状态</p></div><button className="btn primary" onClick={()=>connect()}><Plus/>连接平台账号</button></div>
    <QueryError error={accounts.error || topics.error || options.error || probe.error || login.error}/>
    <div className="accounts-grid"><section className="panel account-panel"><div className="panel-heading"><h2 ref={listHeading} tabIndex={-1}>项目账号</h2>
      <button className="btn" disabled={!rows.length || busy} onClick={()=>probe.mutate()}><Activity/>{probe.isPending?"检查中…":"检查账号状态"}</button></div>
      <div className="filters"><button className="tab" aria-pressed={!verifyOnly} onClick={()=>filter(false)}>全部 {rows.length}</button><button className="tab" aria-pressed={verifyOnly} onClick={()=>filter(true)}>需处理 {attention.length}</button></div>
      <ul className="account-list">{(verifyOnly ? attention : rows).map(a=>{
        const registered = registrationOnly(a)
        const platformLabel = platformNames[a.platform] ?? a.platform
        return <li className="account-item" key={a.id}><div className="account-identity"><Symbol platform={a.platform}/><div><strong>{a.nickname}</strong><small>{accountIdentity(a)}</small>{!topicId && <small>{topics.data?.find(t=>t.id===a.topic_id)?.name ?? "未认领"}</small>}</div></div>
          <div className="account-details">
            <span className={"auth-state " + (registered ? "" : a.health === "healthy" ? "connected" : "pending")}>
              {registered ? "已登记" : labels[a.health] ?? a.health}
            </span>
            <small>{registered ? `${platformLabel}官网登录状态不会同步到工作台` : a.last_health_check_at ? "上次检查 " + localTime(a.last_health_check_at).toLocaleDateString("zh-CN") : "尚无检查记录"}</small>
          </div>
          <div className="account-capability"><span>{capability(a.platform)}</span><small>日配额 {a.daily_quota}{a.last_publish_at && " · 上次发布 "+localTime(a.last_publish_at).toLocaleDateString("zh-CN")}</small></div>
          <div className="account-actions">
            {accountAction(a)}
            <button type="button" className="link-button account-delete" disabled={busy} aria-haspopup="dialog"
              aria-label={`删除${a.nickname}（账号 #${a.id}）`} onClick={e => openDeleteDialog(a, e.currentTarget)}>
              <Trash2 aria-hidden="true"/>删除
            </button>
          </div></li>
      })}</ul>{!(verifyOnly?attention:rows).length && <p className="account-empty">{accounts.isPending?"正在载入…":verifyOnly?"暂无需处理账号":"本项目还没有登记账号"}</p>}
      <div className="panel-footnote" role="status"><ShieldCheck/>{login.isPending ? "等待平台登录…" : feedback}</div></section>
      <section className="panel"><div className="panel-heading"><h2>平台授权入口</h2></div><div className="quick-platforms">{quick.map(p=>choice(p,true))}</div><button className="all-platforms" onClick={()=>connect()}>查看全部 {platforms.length} 个平台<ChevronRight size={16}/></button></section></div>
    <div className="mt-5"><GitHubAccountPanel topicId={topicId}/></div>
    <Dialog open={connection !== null} onOpenChange={next => { if (!next) setConnection(null) }}>
      <DialogContent className="studio studio-dialog">
        {registeredId !== undefined && channel ? <>
          <DialogTitle>{channel.name}账号已登记</DialogTitle>
          <DialogDescription>工作台账号 #{registeredId}。{channel.auth}</DialogDescription>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConnection(null)}>返回账号列表</Button>
            <a ref={nextStepLink} className="btn primary" href={channel.url} target="_blank" rel="noopener noreferrer">
              打开{channel.entry}<ExternalLink aria-hidden="true" size={14}/>
            </a>
          </DialogFooter>
        </> : <>
          <DialogTitle>{officialChannel(platform) ? `登记${platformNames[platform]}账号` : platform ? "连接" + platformNames[platform] : "连接平台账号"}</DialogTitle>
          <DialogDescription>{platform ? project + " · " + capability(platform) : "选择要为「" + project + "」连接的平台。"}</DialogDescription>
          {platform ? <>
            <div className="connect-context"><Symbol platform={platform}/><div><strong>{platformNames[platform]}</strong><small>{connectHint}</small></div></div>
            {channel && <a className="link-button" href={channel.url} target="_blank" rel="noopener noreferrer">{channel.entry}<ExternalLink aria-hidden="true" size={14}/></a>}
            <CreateAccountForm key={platform} loginPlatform={platform} browserLogin={selectedMethod === "browser"}
              defaultTopicId={topicId} onCreated={accountCreated} onCancel={() => connect()}/>
          </> : <div className="platform-grid">{platforms.map(p => choice(p))}</div>}
        </>}
    </DialogContent></Dialog>
    <Dialog open={deleteTarget !== null} onOpenChange={next => { if (!next && !remove.isPending) setDeleteTarget(null) }}>
      <DialogContent className="studio studio-dialog" showCloseButton={false}
        onCloseAutoFocus={event => {
          event.preventDefault()
          const target = deleteTrigger.current?.isConnected ? deleteTrigger.current : listHeading.current
          target?.focus()
        }}>
        <DialogTitle>删除账号</DialogTitle>
        <DialogDescription className="wrap-anywhere">
          {deleteTarget && <>确定从工作台删除「{deleteTarget.nickname}」（{accountIdentity(deleteTarget)}）？平台账号和已发布的内容会保留。</>}
        </DialogDescription>
        {remove.error && <p role="alert" className="text-sm text-destructive">{remove.error.message}</p>}
        <DialogFooter>
          <Button variant="outline" disabled={remove.isPending} onClick={() => setDeleteTarget(null)}>取消</Button>
          <Button variant="destructive" disabled={!deleteTarget || remove.isPending}
            onClick={() => deleteTarget && remove.mutate(deleteTarget)}>
            {remove.isPending ? "正在删除…" : "确认删除"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </>
}
