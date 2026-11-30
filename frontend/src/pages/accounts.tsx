import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Activity, BookOpen, ChevronRight, CirclePlay, ExternalLink, FileText, GitFork, MessageCircle, Plus, ShieldCheck, Video } from "lucide-react"
import { GitHubAccountPanel } from "@/components/github-account"
import { CreateAccountForm } from "@/components/accounts/create-account-form"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { QueryError } from "@/components/query-error"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { api } from "@/lib/api"
import { creatorChannel } from "@/lib/creator-channels"
import { platformNames } from "@/lib/article-labels"
import { localTime } from "@/lib/publication-labels"

const labels:Record<string,string> = {healthy:"已验证",unknown:"待验证",degraded:"受限",banned:"已封禁",expired:"登录过期"}
const quick = ["wechat_mp","zhihu","xiaohongshu","wechat_video"]
const platforms = [...quick,...Object.keys(platformNames).filter(p=>!quick.includes(p))]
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
  const refresh = async()=>{await Promise.all(["accounts","news-desk"].map(k=>client.invalidateQueries({queryKey:[k]})))}
  const probe = useMutation({mutationFn:()=>api.checkAccounts(topicId),onSuccess:refresh})
  const login = useMutation({mutationFn:api.loginAccount,onSuccess:refresh})
  const [open,setOpen] = useState(false)
  const [platform,choose] = useState("")
  const [verifyOnly,filter] = useState(false)
  const project = topics.data?.find(t=>t.id===topicId)?.name ?? "全部项目"
  const rows = accounts.data ?? []
  const attention = rows.filter(a=>a.health!=="healthy")
  const method = (p:string)=>options.data?.[p]?.method
  const capability = (p:string)=>options.data?.[p]?.reviewed_delivery==="draft" ? "保存平台草稿" : options.data?.[p]?.reviewed_delivery==="submit" ? "审核后排程提交" : "本地素材交付"
  function connect(p=""){choose(p);setOpen(true)}
  function choice(p:string,compact=false){
    return <button key={p} className={"platform-choice "+(compact?"compact":"")} onClick={()=>connect(p)}><Symbol platform={p}/><span><strong>{platformNames[p]}</strong><small>{method(p)==="browser"?"本机登录":method(p)==="official"?"官方创作台":method(p)==="configured"?"验证已配置凭证":"登记账号"}</small></span><ChevronRight/></button>
  }
  const channel = creatorChannel(platform)
  return <><div className="page-heading"><div><h1>账号管理</h1><p className="subtitle">{project} · 平台授权与账号状态</p></div><button className="btn primary" onClick={()=>connect()}><Plus/>连接平台账号</button></div>
    <QueryError error={accounts.error || topics.error || options.error || probe.error || login.error}/>
    <div className="accounts-grid"><section className="panel account-panel"><div className="panel-heading"><h2>项目账号</h2>
      <button className="btn" disabled={!rows.length || probe.isPending || login.isPending} onClick={()=>probe.mutate()}><Activity/>{probe.isPending?"检查中…":"检查账号状态"}</button></div>
      <div className="filters"><button className="tab" aria-pressed={!verifyOnly} onClick={()=>filter(false)}>全部 {rows.length}</button><button className="tab" aria-pressed={verifyOnly} onClick={()=>filter(true)}>需处理 {attention.length}</button></div>
      <ul className="account-list">{(verifyOnly ? attention : rows).map(a=>{
        const chan = creatorChannel(a.platform)
        return <li className="account-item" key={a.id}><div className="account-identity"><Symbol platform={a.platform}/><div><strong>{a.nickname}</strong><small>{platformNames[a.platform] ?? a.platform} · {a.profile?.platform_identifier || a.profile?.external_account_id || "#"+a.id}</small>{!topicId && <small>{topics.data?.find(t=>t.id===a.topic_id)?.name ?? "未认领"}</small>}</div></div>
          <div className="account-details"><span className={"auth-state "+(a.health==="healthy"?"connected":"pending")}>{labels[a.health] ?? a.health}</span><small>{a.last_health_check_at?"上次检查 "+localTime(a.last_health_check_at).toLocaleDateString("zh-CN"):"尚无检查记录"}</small></div>
          <div className="account-capability"><span>{capability(a.platform)}</span><small>日配额 {a.daily_quota}{a.last_publish_at && " · 上次发布 "+localTime(a.last_publish_at).toLocaleDateString("zh-CN")}</small></div>
          {method(a.platform)==="official" && chan ? <a className="link-button" href={chan.url} target="_blank" rel="noreferrer">去创作台<ExternalLink size={14}/></a> : method(a.platform) && method(a.platform)!=="official" ? <button className="link-button" disabled={login.isPending || probe.isPending} onClick={()=>login.mutate(a.id)}>验证或登录</button> : <small className="meta">待配置通道</small>}</li>
      })}</ul>{!(verifyOnly?attention:rows).length && <p className="account-empty">{accounts.isPending?"正在载入…":verifyOnly?"暂无需处理账号":"本项目还没有登记账号"}</p>}
      <div className="panel-footnote" role="status"><ShieldCheck/>{login.isPending ? "等待平台登录…" : login.isSuccess ? "账号 #"+login.data+" 已通过登录验证" : probe.isSuccess ? "已取得 "+probe.data.count+" 个账号的检查结果" : "账号状态以上次检查结果为准"}</div></section>
      <section className="panel"><div className="panel-heading"><h2>平台授权入口</h2></div><div className="quick-platforms">{quick.map(p=>choice(p,true))}</div><button className="all-platforms" onClick={()=>connect()}>查看全部 {platforms.length} 个平台<ChevronRight size={16}/></button></section></div>
    <div className="mt-5"><GitHubAccountPanel topicId={topicId}/></div>
    <Dialog open={open} onOpenChange={setOpen}><DialogContent className="studio studio-dialog"><DialogTitle>{platform?"连接"+platformNames[platform]:"连接平台账号"}</DialogTitle><DialogDescription>{platform ? project+" · "+capability(platform) : "选择要为「"+project+"」连接的平台。"}</DialogDescription>
      {platform ? <><div className="connect-context"><Symbol platform={platform}/><div><strong>{platformNames[platform]}</strong><small>{channel?.auth ?? "登记平台账号及其所属项目。"}</small></div></div>
        {channel && <a className="link-button" href={channel.url} target="_blank" rel="noreferrer">{channel.entry}<ExternalLink size={14}/></a>}
        <CreateAccountForm key={platform} loginPlatform={platform} browserLogin={method(platform)==="browser"} defaultTopicId={topicId} onCreated={id=>{setOpen(false);if(method(platform)==="browser")login.mutate(id)}} onCancel={()=>choose("")}/></> :
        <div className="platform-grid">{platforms.map(p=>choice(p))}</div>}
    </DialogContent></Dialog>
  </>
}
