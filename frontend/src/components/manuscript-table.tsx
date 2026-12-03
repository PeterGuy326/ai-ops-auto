import { Link } from "react-router-dom"
import { FileText } from "lucide-react"
import type { Article } from "@/lib/api"
import { articleStatus, hasCover, platformNames } from "@/lib/article-labels"
import { localTime } from "@/lib/publication-labels"
import { ArticleCover } from "@/components/article-cover"
import { PlatformWorkLinks } from "@/components/platform-work-links"

export function ManuscriptTable({groups, library=false}:{groups:Article[][];library?:boolean}) {
  return <div className="table-wrap recent-table"><table><thead><tr><th>稿件</th><th>状态</th><th>平台</th><th>最近更新</th></tr></thead>
    {groups.map(group=><tbody key={group[0].id}>{group.map((a,i)=><tr key={a.id}><td><Link className="article-link" to={"/articles/"+a.id+"?topic="+a.topic_id}>
      {hasCover(a) ? <ArticleCover id={a.id} version={a.updated_at} title={a.title} className="thumb"/> : <span className="thumb placeholder"><FileText size={17}/></span>}<span>{a.title}</span></Link>
      {library && <div className="article-extras">{group.length>1 && !i && <small>同组 {group.length} 份平台稿</small>}<PlatformWorkLinks article={a}/>
        {a.scheduled_at && <small>排程 {localTime(a.scheduled_at).toLocaleString("zh-CN")}</small>}</div>}</td>
      <td><span className={"status "+a.status}>{articleStatus(a)}</span></td><td>{a.target_platforms.map(p=>platformNames[p] ?? p).join("、") || "母稿"}</td>
      <td>{localTime(a.updated_at).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})}</td></tr>)}</tbody>)}</table></div>
}
