// 账号创建表单 — Dialog 内使用。Topic 是 required。
//
// 提交成功后 invalidate ['accounts'] / ['topics'] 让卡片计数刷新。

import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api, type AccountCreate } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { categoryLabel } from "@/lib/topic-utils"

import { platformNames } from "@/lib/article-labels"

const PLATFORMS = Object.entries(platformNames).map(([value, label]) => ({value, label}))

export function CreateAccountForm({
  defaultTopicId,
  loginPlatform,
  browserLogin = false,
  onCreated,
  onCancel,
}: {
  defaultTopicId?: number | null
  browserLogin?: boolean
  loginPlatform?: string
  onCreated?: (id: number) => void
  onCancel?: () => void
}) {
  const qc = useQueryClient()
  const topicsQ = useQuery({ queryKey: ["topics"], queryFn: () => api.topics() })

  const [platform, setPlatform] = useState<string>(loginPlatform ?? "")
  const [nickname, setNickname] = useState(loginPlatform ? platformNames[loginPlatform] : "")
  const [topicId, setTopicId] = useState<string>(
    defaultTopicId ? String(defaultTopicId) : "",
  )
  const [identifier, setIdentifier] = useState("")
  const [quota, setQuota] = useState<string>("5")
  const [error, setError] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: (data: AccountCreate) => api.createAccount(data),
    onSuccess: (account) => {
      qc.invalidateQueries({ queryKey: ["accounts"] })
      qc.invalidateQueries({ queryKey: ["topics"] })
      qc.invalidateQueries({ queryKey: ["news-desk"] })
      onCreated?.(account.id)
    },
    onError: (e: Error) => setError(e.message),
  })

  function submit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    if (!platform) return setError("请选择平台")
    if (!nickname.trim()) return setError("请输入昵称")
    if (!topicId) return setError("请选择所属专题（必选）")
    mut.mutate({
      platform,
      nickname: nickname.trim(),
      platform_identifier: identifier.trim(),
      topic_id: Number(topicId),
      daily_quota: Number(quota) || 5,
    })
  }

  const topics = topicsQ.data ?? []

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="space-y-2">
        <Label htmlFor="account-platform">平台 *</Label>
        <Select value={platform} onValueChange={setPlatform} disabled={!!loginPlatform}>
          <SelectTrigger id="account-platform" className="w-full">
            <SelectValue placeholder="选择发布平台" />
          </SelectTrigger>
          <SelectContent>
            {PLATFORMS.map((p) => (
              <SelectItem key={p.value} value={p.value}>
                {p.label}
                <span className="text-muted-foreground text-xs">
                  · {p.value}
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label htmlFor="account-nickname">昵称 *</Label>
        <Input
          id="account-nickname"
          value={nickname}
          onChange={(e) => setNickname(e.target.value)}
          placeholder="例如 ai-ops-tech-01"
        />
      </div>

      <div className="space-y-2">
        <Label htmlFor="platform-identifier">平台账号标识</Label>
        <Input id="platform-identifier" maxLength={128}
          placeholder={platform === "douyin" ? "例如个人主页上的抖音号" : platform === "wechat_mp" ? "例如公众号原始 ID" : "填写平台显示的账号标识"}
          value={identifier} onChange={e => setIdentifier(e.target.value)}/>
      </div>
      <div className="space-y-2">
        <Label htmlFor="account-topic">
          所属项目 *
        </Label>
        <Select disabled={!!defaultTopicId} value={topicId} onValueChange={setTopicId}>
          <SelectTrigger id="account-topic" className="w-full">
            <SelectValue placeholder="选择一个专题" />
          </SelectTrigger>
          <SelectContent>
            {topics.length === 0 ? (
              <div className="text-muted-foreground px-2 py-3 text-xs">
                暂无专题，请先在"专题"页创建
              </div>
            ) : (
              topics.map((t) => (
                <SelectItem key={t.id} value={String(t.id)}>
                  <span>{t.name}</span>
                  <span className="text-muted-foreground text-xs">
                    · {categoryLabel(t.category)}
                  </span>
                </SelectItem>
              ))
            )}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label htmlFor="account-quota">日发布配额</Label>
        <Input
          id="account-quota"
          type="number"
          min={1}
          max={50}
          value={quota}
          onChange={(e) => setQuota(e.target.value)}
        />
      </div>

      {error && (
        <p className="text-destructive text-sm" role="alert">
          {error}
        </p>
      )}

      <div className="flex justify-end gap-2 pt-2">
        {onCancel && (
          <Button type="button" variant="ghost" onClick={onCancel}>
            取消
          </Button>
        )}
        <Button type="submit" disabled={mut.isPending}>
          {mut.isPending ? "登记中…" : browserLogin ? "登记并打开登录窗口" : "登记账号"}
        </Button>
      </div>
    </form>
  )
}
