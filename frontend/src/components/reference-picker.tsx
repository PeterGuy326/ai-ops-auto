import { useState } from "react"
import { useInfiniteQuery } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { QueryError } from "@/components/query-error"
import { listReferences, referenceName, referencePageSize, referenceStatus, referenceTypes } from "@/lib/references"

export function ReferenceTagFilter({ tag, onChange }: { tag: string; onChange: (tag: string) => void }) {
  return <label className="flex items-center gap-2 text-sm">标签类型
    <select className="rounded-md border bg-background px-2 py-1" value={tag} onChange={e => onChange(e.target.value)}>
      <option value="">全部</option>
      {referenceTypes.map(type => <option key={type}>{type}</option>)}
    </select>
  </label>
}

export function ReferencePicker({ ids, change, capturedOnly = false }: {
  ids: number[]; change: (ids: number[]) => void; capturedOnly?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [tag, setTag] = useState("")
  const library = useInfiniteQuery({
    queryKey: ["references", "links", tag],
    queryFn: ({ pageParam }) => listReferences(tag, pageParam, true),
    enabled: open,
    initialPageParam: undefined as number | undefined,
    getNextPageParam: page => page.length === referencePageSize ? page.at(-1)?.id : undefined,
  })
  const choices = library.data?.pages.flat() ?? []
  return <details className="rounded-md border p-3" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer text-sm font-medium">从参考库选择（{ids.length}/5）</summary>
    {open && <div className="mt-2 space-y-2">
      <ReferenceTagFilter tag={tag} onChange={setTag}/>
      {ids.length > 0 && <Button type="button" size="sm" variant="ghost" onClick={() => change([])}>清空选择</Button>}
      {library.isLoading && <p role="status">正在读取收藏…</p>}
      {library.isSuccess && !choices.length && <p>没有匹配的收藏。</p>}
      <div className="max-h-52 overflow-auto">
        {choices.map(item => {
          const checked = ids.includes(item.id)
          return <label key={item.id} className="flex items-start gap-2 py-2 text-sm">
            <input type="checkbox" className="mt-1" checked={checked}
              disabled={!checked && (ids.length >= 5 || (capturedOnly && item.status !== "captured"))}
              onChange={e => change(e.target.checked ? [...ids, item.id] : ids.filter(id => id !== item.id))}/>
            <span className="min-w-0 break-words">{referenceName(item)}
              <small className="block text-muted-foreground">{[item.platform, ...item.tags, referenceStatus[item.status]].filter(Boolean).join(" · ")}</small>
            </span>
          </label>
        })}
      </div>
      {library.hasNextPage && <Button type="button" size="sm" variant="outline" disabled={library.isFetchingNextPage}
        onClick={() => void library.fetchNextPage()}>加载更多</Button>}
      <QueryError error={library.error}/>
    </div>}
  </details>
}
