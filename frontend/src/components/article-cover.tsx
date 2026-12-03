import { useState } from "react"
import { coverUrl } from "@/lib/api"
import { cn } from "@/lib/utils"

export function ArticleCover({ id, title, version, className, priority = false }: {
  id: number; title: string; version?: string; className?: string; priority?: boolean
}) {
  const src = coverUrl(id) + (version ? "?v=" + encodeURIComponent(version) : "")
  const [failedSrc, setFailedSrc] = useState<string>()
  if (src === failedSrc) return null
  return <img src={src} alt={`${title} · 封面`} loading={priority ? "eager" : "lazy"}
    decoding="async" width={1280} height={720} onError={() => setFailedSrc(src)}
    className={cn("block w-full object-cover", className)}/>
}
