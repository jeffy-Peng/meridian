const companiesFixture = [
  {id:"tencent",name:"腾讯",region:"china"},
  {id:"openai",name:"OpenAI",region:"global"}
];
const demoEvents = Array.from({length:25}, (_, i) => ({
  id:i + 1,event_key:"demo-" + i, company_id:companiesFixture[i%2].id,
  company_name:companiesFixture[i%2].name, title:"模拟事件" + i,
  summary:"测试摘要" + i, url:"https://example.org/" + i,
  event_type:"launch",event_group:"product",source_tier:i%2 ? "B":"A",
  tags:[{id:"type:launch",label:"发布"}],is_selected:i%3===0 ? 1:0,
  decision_state:i===0?"important_unverified":i===3?"important_confirmed":"",
  evidence_sources:i===3?[{url:"https://example.org/3"},{url:"https://example.net/3",source_name:"第二来源"}]:[],
  importance_score:i%3===0 ? 70+i : null,
  event_day:"2026-10-25", published_at:"2026-10-25T00:" + String(59-i) + ":00Z",
  published_precision:i===3?"date":"datetime",cluster_count:i===3?2:1
}));
window.fetch = async url => {
  const {pathname,searchParams:p} = new URL(url, location.href);
  if(pathname==="/api/overview") return Response.json({
    companies:companiesFixture,filters:{
      event_types:[{id:"launch",label:"发布"}],event_groups:[{id:"product",label:"产品"}],
      source_policy:[{tier:"A",label:"官方",categories:["公告"]},{tier:"B",label:"报道",categories:["媒体"]}]
    },refresh:{freshness:{is_stale:true,age_hours:4},active_sources:1,total_sources:2,
      source_health:{repeatedly_failing_sources:1}}
  });
  if(pathname==="/api/sources") return Response.json({items:[]});
  if(pathname!=="/api/events") throw Error("Unexpected request");
  const page=Number(p.get("page")), size=Number(p.get("page_size"));
  const rows=demoEvents.filter(e =>
    (p.get("mode")!=="selected" || e.is_selected)
    && (!p.get("company") || p.get("company").split(",").includes(e.company_id))
    && (!p.get("source_tier") || p.get("source_tier")===e.source_tier)
    && e.title.includes(p.get("q") || ""));
  if(p.get("sort")==="hot") rows.sort((a,b)=>b.importance_score-a.importance_score);
  return Response.json({items:rows.slice((page-1)*size,page*size),
    pagination:{page,page_size:size,total:rows.length,total_pages:Math.max(1, Math.ceil(rows.length/size))}});
};
