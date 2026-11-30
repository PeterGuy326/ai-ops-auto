import { Link } from "react-router-dom"
import { ChevronRight } from "lucide-react"
import { useTopicFilter } from "@/hooks/use-topic-filter"

const groups = [
  {name:"内容策划", pages:[["科技热点","/news"],["内容路线","/line"],["AI 商业本体论","/team"]]},
  {name:"运营管理", pages:[["运营总览","/dashboard"],["专题管理","/topics"]]},
]
export default function Tools(){
  const {topicId} = useTopicFilter()
  return <><div className="page-heading"><h1>运营工具</h1></div><div className="tools-grid">{groups.map(group=><section key={group.name} className="panel inspector"><h2>{group.name}</h2>{group.pages.map(([name,path])=><Link key={path} className="result" to={path+(topicId?"?topic="+topicId:"")}>{name}<ChevronRight size={16}/></Link>)}</section>)}</div></>
}
