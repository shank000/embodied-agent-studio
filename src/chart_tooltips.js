/* Enhance the chart's existing recorded values; no interpolation or data requests. */
export function installChartTooltips(doc=document){
  if(doc.body.dataset.chartTooltips==='ready')return ()=>{};
  doc.body.dataset.chartTooltips='ready';
  const win=doc.defaultView,seen=new WeakSet();
  const tip=doc.createElement('div');tip.id='tieract-chart-tooltip';tip.className='chart-tooltip';tip.setAttribute('role','tooltip');tip.hidden=true;
  const heading=doc.createElement('strong'),detail=doc.createElement('span');tip.append(heading,detail);doc.body.append(tip);
  let active=null,guide=null;
  const points=svg=>[...svg.querySelectorAll('.chart-series circle')];
  function info(point){
    const svg=point.closest('svg.metric-chart'),raw=point.dataset.chartLabel||point.querySelector('title')?.textContent||'';
    const split=raw.lastIndexOf('：');
    const label=split<0?raw:raw.slice(0,split),value=split<0?'':raw.slice(split+1);
    const series=svg.getAttribute('aria-label')||'记录数值';
    const unit=/tokens/i.test(series)?' tokens':/耗时|时间/.test(series)?' 秒':'';
    return {svg,label,detail:`${series}：${value}${unit}`};
  }
  function hide(){
    active?.classList.remove('chart-point-active');active?.removeAttribute('aria-describedby');active=null;
    guide?.remove();guide=null;tip.hidden=true;
  }
  function show(point,clientX,clientY){
    if(active!==point){hide();active=point;}
    const value=info(point);heading.textContent=value.label;detail.textContent=value.detail;
    point.classList.add('chart-point-active');point.setAttribute('aria-describedby',tip.id);
    if(!guide){
      guide=doc.createElementNS('http://www.w3.org/2000/svg','line');guide.classList.add('chart-hover-guide');guide.setAttribute('aria-hidden','true');
      value.svg.insertBefore(guide,value.svg.querySelector('.chart-series'));
    }
    const x=point.getAttribute('cx');guide.setAttribute('x1',x);guide.setAttribute('x2',x);
    const grid=[...value.svg.querySelectorAll('.chart-grid line')].map(line=>Number(line.getAttribute('y1'))).filter(Number.isFinite);
    guide.setAttribute('y1',String(grid.length?Math.min(...grid):20));guide.setAttribute('y2',String(grid.length?Math.max(...grid):207));
    tip.hidden=false;
    const vw=win.innerWidth||1280,vh=win.innerHeight||800,tw=tip.offsetWidth||240,th=tip.offsetHeight||76;
    const left=Math.max(12,Math.min(clientX+16,vw-tw-12));
    const top=clientY+th+22>vh?Math.max(12,clientY-th-14):clientY+18;
    tip.style.left=`${left}px`;tip.style.top=`${top}px`;
  }
  function prepare(svg){
    if(seen.has(svg))return;seen.add(svg);svg.setAttribute('role','group');
    points(svg).forEach((point,index)=>{
      const value=info(point);point.dataset.chartLabel=point.querySelector('title')?.textContent||'';
      point.setAttribute('tabindex',index===0?'0':'-1');point.setAttribute('role','img');
      point.setAttribute('aria-label',`${value.label}，${value.detail}`);
      // The custom tooltip also works between points; avoid a delayed second native tooltip.
      point.querySelector('title')?.remove();
    });
  }
  function scan(node){
    if(node.nodeType!==1)return;
    if(node.matches('svg.metric-chart'))prepare(node);
    for(const svg of node.querySelectorAll('svg.metric-chart'))prepare(svg);
  }
  function nearest(event){
    const svg=event.target.closest?.('svg.metric-chart');if(!svg)return null;
    prepare(svg);const list=points(svg);if(!list.length)return null;
    const rect=svg.getBoundingClientRect();if(!rect.width||!rect.height)return null;
    const box=(svg.getAttribute('viewBox')||'0 0 640 265').split(/\s+/).map(Number);
    const x=(event.clientX-rect.left)/rect.width*box[2]+box[0];
    const y=(event.clientY-rect.top)/rect.height*box[3]+box[1];
    const grid=[...svg.querySelectorAll('.chart-grid line')];
    if(grid.length){
      const ys=grid.map(line=>Number(line.getAttribute('y1')));
      if(y<Math.min(...ys)-12||y>Math.max(...ys)+12)return null;
    }
    const candidate=list.reduce((best,point)=>Math.abs(Number(point.getAttribute('cx'))-x)<Math.abs(Number(best.getAttribute('cx'))-x)?point:best,list[0]);
    return candidate;
  }
  const move=event=>{if(event.pointerType==='touch')return;const point=nearest(event);if(point)show(point,event.clientX,event.clientY);else hide();};
  const touch=event=>{if(event.pointerType!=='touch')return;const point=nearest(event);if(point)show(point,event.clientX,event.clientY);};
  const focus=event=>{
    if(!event.target.matches?.('.metric-chart .chart-series circle'))return;
    const rect=event.target.getBoundingClientRect();show(event.target,rect.left+rect.width/2,rect.top);
  };
  const keys=event=>{
    if(event.key==='Escape'){hide();return;}
    const current=event.target;
    if(!current.matches?.('.metric-chart .chart-series circle'))return;
    const list=points(current.closest('svg')),index=list.indexOf(current);
    const next=event.key==='ArrowRight'?Math.min(list.length-1,index+1):event.key==='ArrowLeft'?Math.max(0,index-1):event.key==='Home'?0:event.key==='End'?list.length-1:null;
    if(next===null)return;event.preventDefault();
    for(const point of list)point.setAttribute('tabindex',point===list[next]?'0':'-1');
    list[next].focus?.();focus({target:list[next]});
  };
  const leave=event=>{if(event.target.matches?.('svg.metric-chart'))hide();};
  const blur=event=>{if(event.target.matches?.('.metric-chart .chart-series circle'))hide();};
  const events=[['pointermove',move],['pointerup',touch],['focusin',focus],['focusout',blur],['keydown',keys],['pointerleave',leave,true],['scroll',hide,true]];
  for(const [type,handler,capture] of events)doc.addEventListener(type,handler,capture);
  win.addEventListener?.('resize',hide);scan(doc.body);
  const observer=new win.MutationObserver(changes=>{
    if(active&&!active.isConnected)hide();
    for(const change of changes)for(const node of change.addedNodes)scan(node);
  });
  observer.observe(doc.body,{childList:true,subtree:true});
  return ()=>{observer.disconnect();for(const [type,handler,capture] of events)doc.removeEventListener(type,handler,capture);win.removeEventListener?.('resize',hide);hide();tip.remove();delete doc.body.dataset.chartTooltips;};
}
