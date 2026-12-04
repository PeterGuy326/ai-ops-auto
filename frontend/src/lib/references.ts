import { request } from "@/lib/api"

export const referenceTypes = ["文笔", "排版", "封面风格", "图卡风格", "视频结构", "选题角度"]

export type Outline = {
  headings: { level: number; text: string }[]
  paragraph_lengths: number[]
  opening: string
  opening_style: string
  image_positions: number[]
  inline_image_count: number
  unplaced_image_count: number
  has_cover: boolean
}

export type SavedReference = {
  id: number
  url: string | null
  action: "forward" | "note"
  platform: string | null
  status: "pending" | "captured" | "unavailable" | "saved"
  tags: string[]
  channel: string
  message_id: string
  text: string
  received_at: string
  snapshot: {
    title?: string
    author?: string
    text?: string
    cover?: string | null
    images?: string[]
    published_at?: string | null
    final_url?: string
    reason?: string
  } | null
}

export type PinnedReference = {
  id: number
  version: string
  title: string
  author: string | null
  platform: string
  channel: string
  message_id: string
  received_at: string
  url: string
  status: SavedReference["status"]
  tags: string[]
  structure: Outline
}

type ManuscriptVersion = { version: string; title: string; structure: Outline }
export type VersionReferences = ManuscriptVersion & { inputs: PinnedReference[]; selected: PinnedReference[] }
export type ManuscriptReferences = { current: ManuscriptVersion; versions: VersionReferences[] }

export const referencePageSize = 20

export const referenceStatus = {
  pending: "等待抓取",
  captured: "已保存快照",
  unavailable: "快照不可用",
  saved: "已收藏",
}

export function listReferences(tag: string, before?: number, forwardOnly = false) {
  const params = new URLSearchParams({ limit: String(referencePageSize) })
  if (forwardOnly) params.set("action", "forward")
  if (tag) params.set("tag", tag)
  if (before) params.set("before", String(before))
  return request<SavedReference[]>("/references?" + params)
}

export function referenceName(entry: SavedReference) {
  return entry.snapshot?.title || entry.url || entry.text.slice(0, 80)
}

export function safeSource(value: string | null | undefined) {
  if (!value) return
  try {
    const url = new URL(value)
    if (["https:", "http:"].includes(url.protocol) && !url.username && !url.password) return url.href
  } catch { return }
}
