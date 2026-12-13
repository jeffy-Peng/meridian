// Synthetic API. Never contact an upstream service.
const companies = [{id:"openai", name:"OpenAI",region:"global"},{id:"tencent",name:"腾讯",region:"china"}];
window.rows = ["发布开发者工具", "调整云服务价格", "公布季度业绩", "预告下周产品发布会"].map((title,i)=>({
  ...{id:i+1,event_key:"fixture-"+i,company_id:companies[i%2].id,company_name:companies[i%2].name},
  title,summary:"离线交互测试样本",url:"https://example.invalid/"+i,
  published_at:"2026-10-01T1"+i+":00:00Z",is_selected:+(i<2),importance_score:i<2?90-i:null
}));
window.fetch = async (path,options) => {
  const u = new URL(path, location.href), q = u.searchParams;
  if (u.pathname === '/api/overview') return Response.json({companies,filters:{event_types:[],source_policy:[]}});
  if (u.pathname !== '/api/events') throw Error('unexpected request '+path);
  if(window.fault && q.get('sort')==='time') return new Response('offline',{status:503});
  if(window.race && q.get('company')==='openai') await new Promise(r=>setTimeout(r,90));
  const items = rows.filter(x=>(!q.has('company')||q.get('company').split(',').includes(x.company_id))
    && (q.get('mode')==='all'||x.is_selected) && x.title.includes(q.get('q')||''));
  return {ok:true,json:async()=>({items,pagination:{total:items.length,page:1,total_pages:1,page_size:20}})};
};
