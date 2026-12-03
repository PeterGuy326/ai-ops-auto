import { Link } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { ChevronRight } from "lucide-react"
import { useTopicFilter } from "@/hooks/use-topic-filter"
import { api } from "@/lib/api"
import { QueryError } from "@/components/query-error"

const groups = [
  {name:"内容策划", pages:[["科技热点","/news"],["内容路线","/line"],["AI 商业本体论","/team"]]},
  {name:"运营管理", pages:[["运营总览","/dashboard"],["专题管理","/topics"]]},
]
export default function Tools(){
  const {topicId} = useTopicFilter()
  const collaboration = useQuery({queryKey:["news-collaboration",topicId], enabled:!!topicId,
    queryFn:()=>api.newsCollaboration(topicId!)})
  const projectLabels: Record<string,string> = {"/news":"项目选题与订阅","/line":"项目内容路线","/team":"项目协作与 GitHub"}
  return <><div className="page-heading"><h1>运营工具</h1></div>
    <QueryError error={collaboration.error}/>
    <div className="tools-grid">{groups.map(group=><section key={group.name} className="panel inspector">
      <h2>{group.name}</h2>
      {group.pages.filter(([,path])=>path!=="/team" || !topicId || collaboration.data?.enabled)
        .map(([name,path])=><Link key={path} className="result" to={path+(topicId?"?topic="+topicId:"")}>
          {(topicId && projectLabels[path]) || name}<ChevronRight size={16}/>
        </Link>)}
    </section>)}</div></>
}
