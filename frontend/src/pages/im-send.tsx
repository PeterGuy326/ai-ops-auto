import { useState, type FormEvent } from "react"
import { useQuery } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { request } from "@/lib/api"

const names: Record<string, string> = { dingtalk: "钉钉", feishu: "飞书", wecom: "企业微信" }
const statuses: Record<string, string> = {
  sent: "发送成功", failed: "发送失败", not_configured: "未配置",
  not_authorized: "未获授权", unknown: "结果未知", pending: "等待平台回执",
}

type Message = {
  id: string
  channel: string
  peer: string
  sent_at: string
  status: string
  code: string
  platform_id?: string
}

type Inbox = {
  channels: { channel: string; configured: boolean; targets: string[] }[]
  messages: Message[]
}

type Draft = { channel: string; to: string; text: string; request_id: string }

export default function ImSend() {
  const log = useQuery({ queryKey: ["personal-im"], queryFn: () => request<Inbox>("/im/messages") })
  const [channel, setChannel] = useState("")
  const [target, setTarget] = useState("")
  const [text, setText] = useState("")
  const [draft, setDraft] = useState<Draft>()
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState("")
  const selected = log.data?.channels.find(item => item.channel === channel)

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected?.configured || !selected.targets.includes(target) || !text.trim()) return
    setDraft({ channel, to: target, text, request_id: crypto.randomUUID() })
    setResult("")
  }

  async function send() {
    if (!draft || busy) return
    setBusy(true)
    try {
      const receipt = await request<Message>("/im/send", {
        method: "POST", body: JSON.stringify(draft),
      })
      setResult(statuses[receipt.status] || receipt.status)
      if (receipt.status === "sent") setText("")
    } catch {
      setResult("未获得工作台回执。请核对下方记录后再决定是否重新发送。")
    } finally {
      setBusy(false)
      setDraft(undefined)
      await log.refetch()
    }
  }

  return <div className="mx-auto max-w-4xl space-y-6">
    <h1 className="text-2xl font-semibold">IM 发送</h1>
    {log.isError && <p role="alert">{log.error.message}</p>}
    <form className="grid gap-4 rounded-lg border p-4" onSubmit={review}>
      <label className="grid gap-1">通道
        <select className="rounded border bg-background p-2" value={channel} required disabled={!!draft}
          onChange={event => { setChannel(event.target.value); setTarget("") }}>
          <option value="">选择通道</option>
          {log.data?.channels.map(item => <option key={item.channel} value={item.channel} disabled={!item.configured}>
            {names[item.channel]}{item.configured ? "" : "（未配置）"}
          </option>)}
        </select>
      </label>
      <label className="grid gap-1">收件人
        <select className="rounded border bg-background p-2" value={target} required disabled={!selected || !!draft}
          onChange={event => setTarget(event.target.value)}>
          <option value="">{selected && !selected.targets.length ? "没有授权收件人" : "选择收件人"}</option>
          {selected?.targets.map(name => <option key={name} value={name}>{name}</option>)}
        </select>
      </label>
      <label className="grid gap-1">消息
        <textarea className="min-h-24 rounded border bg-background p-2" value={text} required maxLength={4000}
          disabled={!!draft} onChange={event => setText(event.target.value)} />
      </label>
      <Button className="justify-self-start" disabled={!target || !text.trim() || !!draft}>核对发送内容</Button>
    </form>
    {draft && <section className="space-y-3 rounded-lg border p-4" aria-label="确认发送">
      <p>通过{names[draft.channel]}发送给「{draft.to}」</p>
      <p className="whitespace-pre-wrap break-words">{draft.text}</p>
      <div className="flex gap-2">
        <Button onClick={send} disabled={busy}>确认发送</Button>
        <Button variant="outline" onClick={() => setDraft(undefined)} disabled={busy}>返回编辑</Button>
      </div>
    </section>}
    <p role="status">{result}</p>
    <section className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">发送记录</h2>
        <Button variant="outline" onClick={() => log.refetch()}>刷新记录</Button>
      </div>
      {log.data?.messages.length === 0 && <p>暂无发送记录</p>}
      {!!log.data?.messages.length && <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead><tr><th>时间</th><th>通道</th><th>收件人</th><th>状态</th><th>平台回执</th></tr></thead>
          <tbody>{log.data.messages.map(row => <tr key={row.id} className="border-t">
            <td className="p-2">{new Date(row.sent_at).toLocaleString()}</td>
            <td>{names[row.channel]}</td><td>{row.peer}</td>
            <td title={row.code}>{statuses[row.status] || row.status}</td><td>{row.platform_id || "—"}</td>
          </tr>)}</tbody>
        </table>
      </div>}
    </section>
  </div>
}
