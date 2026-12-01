import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { request, post, type ArticleDetail } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { FieldSelect, SelectItem } from "@/components/ui/select"
import { QueryError } from "@/components/query-error"

type Transfer = {id:number; account_id:number; state:string; transfer_id:string|null}
type Inbox = {enabled:boolean; sha256:string; accounts:{id:number;name:string}[]; transfers:Transfer[]}
const status:Record<string,string> = {
  starting:"已登记交付，等待平台回执", uploading:"正在上传", processing:"上传已接收，平台处理中",
  inbox:"已送达 TikTok 收件箱，请打开通知继续编辑", creator_finished:"创作者已在 TikTok 完成投稿",
  unknown:"传输结果待核对", failed:"平台确认传输失败", rejected:"平台拒绝创建草稿，请核对授权",
}

export function TikTokInbox({article}:{article:ArticleDetail}) {
  const [open,setOpen] = useState(false)
  const [account,setAccount] = useState("")
  const [consent,setConsent] = useState(false)
  const client = useQueryClient()
  const path = "/topics/"+article.topic_id+"/articles/"+article.id+"/tiktok-inbox"
  const key = ["tiktok-inbox", article.id]
  const query = useQuery({queryKey:key, queryFn:()=>request<Inbox>(path), enabled:open})
  const state = query.data
  const destination = state?.accounts.find(a=>String(a.id)===account)
  const existing = state?.transfers.find(t=>String(t.account_id)===account)
  const submit = useMutation({mutationFn:()=>post<Transfer>(path, {
    account_id:Number(account), sha256:state!.sha256, approve_upload:true,
  }), onSuccess:()=>{ setConsent(false); return client.invalidateQueries({queryKey:key}) }})
  const check = useMutation({mutationFn:(id:number)=>post<Transfer>(path+"/"+id+"/check", {}),
    onSuccess:()=>client.invalidateQueries({queryKey:key})})
  return <details onToggle={e=>setOpen(e.currentTarget.open)}><summary className="cursor-pointer">交付 TikTok 草稿</summary>
    <div className="mt-2 space-y-2"><p>将本页 MP4 送到所选账号的 TikTok 收件箱。打开手机通知后可编辑文案、设置可见范围并确认投稿。</p>
      <QueryError error={query.error || submit.error || check.error}/>
      {state && (!state.enabled ? <p>服务端尚未启用收件箱交付，可下载成片后到 TikTok 手动上传。</p>
        : !state.accounts.length ? <p>请先在本项目添加已获授权的 TikTok 账号。</p> : <>
          <Label htmlFor="tiktok-destination">收件账号</Label>
          <FieldSelect id="tiktok-destination" value={account} placeholder="选择本项目账号"
            onValueChange={v=>{setAccount(v);setConsent(false)}}>
            {state.accounts.map(a=><SelectItem key={a.id} value={String(a.id)}>{a.name}</SelectItem>)}
          </FieldSelect>
          {destination && (!existing || ["failed","rejected"].includes(existing.state)) && <>
            <label className="flex items-center gap-2"><input type="checkbox" checked={consent}
              onChange={e=>setConsent(e.target.checked)}/>我已预览此成片，同意发送到「{destination.name}」的收件箱</label>
            <Button disabled={!consent || submit.isPending} onClick={()=>submit.mutate()}>确认上传到收件箱</Button>
          </>}
        </>)}
      {state?.transfers.map(t=><div key={t.id}><p>{state.accounts.find(a=>a.id===t.account_id)?.name || "账号 #"+t.account_id}
        {" · "+status[t.state]}{t.transfer_id && " · 传输编号 "+t.transfer_id}</p>
        {t.transfer_id && !["failed","rejected","creator_finished"].includes(t.state) &&
          <Button variant="outline" size="sm" disabled={check.isPending} onClick={()=>check.mutate(t.id)}>查询交付状态</Button>}</div>)}
    </div></details>
}
