import { useState } from "react"
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { QueryError } from "@/components/query-error"
import { ReferenceTagFilter } from "@/components/reference-picker"
import { post, request } from "@/lib/api"
import { listReferences, referenceName, referencePageSize, referenceStatus, referenceTypes, safeSource, type SavedReference } from "@/lib/references"
import { Input } from "@/components/ui/input"

function ReferenceCard({ entry }: { entry: SavedReference }) {
  const client = useQueryClient()
  const [removing, setRemoving] = useState(false)
  const tags = useMutation({
    mutationFn: (updated: string[]) => request(`/references/${entry.id}/tags`, {
      method: "PATCH", body: JSON.stringify({tags: updated}),
    }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["references"] }),
  })
  const remove = useMutation({
    mutationFn: () => request(`/references/${entry.id}`, { method: "DELETE" }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["references"] }),
  })
  const snapshot = entry.snapshot
  const source = safeSource(entry.url)
  const link = safeSource(snapshot?.final_url)
  const cover = safeSource(snapshot?.cover)
  return <Card>
    <CardHeader>
      <CardTitle className="break-words"><h2>{referenceName(entry)}</h2></CardTitle>
      <p className="text-sm text-muted-foreground">
        {[entry.platform, snapshot?.author, entry.channel === "feishu" ? "飞书" : entry.channel,
          entry.received_at, referenceStatus[entry.status]].filter(Boolean).join(" · ")}
      </p>
    </CardHeader>
    <CardContent className="space-y-3 text-sm">
      <div className="flex flex-wrap gap-3">
        {source && <a className="underline" href={source} target="_blank" rel="noreferrer">原链接</a>}
        {link && link !== source && <a className="underline" href={link} target="_blank" rel="noreferrer">快照来源</a>}
        {cover && <a className="underline" href={cover} target="_blank" rel="noreferrer">查看原封面</a>}
      </div>
      <fieldset disabled={tags.isPending || remove.isPending} className="flex flex-wrap gap-x-4 gap-y-2">
        <legend className="mb-1">标签</legend>
        {[...new Set([...referenceTypes, ...entry.tags])].map(type => <label className="flex items-center gap-1.5" key={type}>
          <input type="checkbox" checked={entry.tags.includes(type)} onChange={e =>
            tags.mutate(e.target.checked ? [...entry.tags, type] : entry.tags.filter(t => t !== type))}/>{type}
        </label>)}
      </fieldset>
      {snapshot?.reason && <p>{snapshot.reason}</p>}
      <details>
        <summary className="cursor-pointer">收藏记录{snapshot?.text ? "与快照" : ""}</summary>
        <p className="mt-2 break-words text-muted-foreground">消息 {entry.message_id}</p>
        <p className="whitespace-pre-wrap break-words">{entry.text}</p>
        {snapshot?.text && <p className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap break-words">{snapshot.text}</p>}
        {(snapshot?.images ?? []).some(safeSource) && <ul className="mt-2 flex flex-wrap gap-3">
          {snapshot?.images?.map((image, i) => {
            const url = safeSource(image)
            return url && <li key={i}><a className="underline" href={url} target="_blank" rel="noreferrer">原图 {i + 1}</a></li>
          })}
        </ul>}
      </details>
      {removing ? <div className="flex items-center gap-2">
        <Button type="button" variant="destructive" size="sm" disabled={remove.isPending} onClick={() => remove.mutate()}>确认移出收藏</Button>
        <Button type="button" variant="ghost" size="sm" onClick={() => setRemoving(false)}>取消</Button>
      </div> : <Button type="button" variant="ghost" size="sm" onClick={() => setRemoving(true)}>移出收藏</Button>}
      <QueryError error={tags.error || remove.error}/>
    </CardContent>
  </Card>
}

export default function References() {
  const client = useQueryClient()
  const [tag, setTag] = useState("")
  const [url, setUrl] = useState("")
  const library = useInfiniteQuery({
    queryKey: ["references", "library", tag],
    queryFn: ({ pageParam }) => listReferences(tag, pageParam),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: page => page.length === referencePageSize ? page.at(-1)?.id : undefined,
    refetchInterval: state => state.state.data?.pages.some(page => page.some(item => item.status === "pending")) ? 3000 : false,
  })
  const add = useMutation({
    mutationFn: () => post("/im/inbound", {channel: "workbench", message_id: crypto.randomUUID(), text: url.trim()}),
    onSuccess: async () => { setUrl(""); await client.invalidateQueries({ queryKey: ["references"] }) },
  })
  return <main className="mx-auto w-full max-w-5xl space-y-4">
    <h1 className="text-2xl font-semibold">参考库</h1>
    <form className="flex items-end gap-2" onSubmit={e => { e.preventDefault(); add.mutate() }}>
      <label className="grid w-full max-w-xl gap-1 text-sm">原链接
        <Input required type="url" value={url} onChange={e => setUrl(e.target.value)} placeholder="https://"/>
      </label>
      <Button disabled={!safeSource(url) || add.isPending}>{add.isPending ? "正在收藏…" : "收藏链接"}</Button>
    </form>
    <ReferenceTagFilter tag={tag} onChange={setTag}/>
    <QueryError error={library.error || add.error}/>
    {library.isLoading && <p role="status">正在读取收藏…</p>}
    {library.isSuccess && !library.data.pages[0]?.length && <p className="text-sm text-muted-foreground">没有匹配的收藏。</p>}
    {library.data?.pages.flat().map(entry => <ReferenceCard key={entry.id} entry={entry}/>)}
    {library.hasNextPage && <Button type="button" variant="outline" disabled={library.isFetchingNextPage}
      onClick={() => void library.fetchNextPage()}>加载更多</Button>}
  </main>
}
