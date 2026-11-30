import { useState } from "react"
import { coverUrl } from "@/lib/api"
import { cn } from "@/lib/utils"

export function ArticleCover({ id, title, className, priority = false }: {
  id: number; title: string; className?: string; priority?: boolean
}) {
  const [failedId, setFailedId] = useState<number>()
  if (id === failedId) return null
  return <img src={coverUrl(id)} alt={`${title} · 封面`} loading={priority ? "eager" : "lazy"}
    decoding="async" width={1280} height={720} onError={() => setFailedId(id)}
    className={cn("block w-full object-cover", className)}/>
}
