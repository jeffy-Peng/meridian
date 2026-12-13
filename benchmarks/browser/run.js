async ({seed,count}) => {
  const $ = s=>document.querySelector(s), all=s=>[...document.querySelectorAll(s)];
  const selected=new Set(), saved=new Set();
  const actions = ['.nav-item','.nav-item','[data-mode=selected]','[data-mode=all]',
    '#eventList [data-favorite-key]','#eventList [data-day-sort]','#themeToggle',
    '[data-side-tab=favorites]','[data-side-tab=companies]','#clearFiltersBtn'];
  let mode='all';
  const counts=actions.map(()=>0);
  window.trace=[];
  for(let i=0;i<count;i++){
    seed=(Math.imul(seed,1664525)+1013904223)>>>0;
    let n=seed%actions.length;
    let el=all(actions[n])[n===1?1:0];
    if(!el || el.disabled){n=3;el=$(actions[n])}
    counts[n]++;
    trace.push(n);
    if(n<2){
      const id=['tencent','openai'][n];
      if(!selected.delete(id)) selected.add(id);
    }
    if(n===9) selected.clear();
    if(n===2||n===3) mode=el.dataset.mode;
    if(n===4 && !saved.delete(el.dataset.favoriteKey)) saved.add(el.dataset.favoriteKey);
    el.click();
    // Drain the fixture's response promises between operations.
    for(let j=0;j<12;j++) await Promise.resolve();
    if (i%100===99) await new Promise(r=>setTimeout(r,0));
    const expect=rows.filter(x=>(mode==='all'||x.is_selected)&&(!selected.size||selected.has(x.company_id))).map(x=>x.title).sort();
    const actual=all('#eventList h3').map(x=>x.textContent.trim()).sort();
    if(JSON.stringify(actual)!==JSON.stringify(expect))throw Error('filter '+i+' '+actual+' vs '+expect);
    const persisted=JSON.parse(localStorage.getItem('meridian-favorites-v1')||'[]').map(x=>x.favorite_key).sort();
    if(JSON.stringify(persisted)!==JSON.stringify([...saved].sort()))throw Error('favorites '+i);
    if($('#eventList').getAttribute('aria-busy')==='true')throw Error('busy '+i);
  }
  return {counts,actions,saved:[...saved]};
}
