import {updateTraceZoom} from './trace_zoom.js';
import {traceModels,traceGroups} from './trace_models.js';
import {modelRoutingStrategyNames} from './task_graph.js';
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const sec=x=>Number.isFinite(x)?`${x.toFixed(2)} s`:'未记录';
const roundLabel=s=>s.round>0?`第 ${s.round} 轮`:s.lane==='model'&&s.round===0?'初始规划':'会话';
const count=x=>Number.isFinite(x)?x.toLocaleString('zh-CN'):'未知';
const money=c=>{
  const reference=!!c?.has_reference||c?.status==='reference'||c?.reference_amount_usd!=null;
  const prefix=reference?'reference_':'',label=reference?'API 等价参考（非订阅扣费） ':'';
  const amount=c?.[prefix+'amount_usd'],known=c?.['known_'+prefix+'amount_usd'];
  const min=c?.[prefix+'amount_min_usd'],max=c?.[prefix+'amount_max_usd'];
  return label+(Number.isFinite(amount)?`$${amount.toFixed(6)}`:
    Number.isFinite(min)&&Number.isFinite(max)?`$${min.toFixed(6)} ～ $${max.toFixed(6)}`:
    known>0?`已知 $${known.toFixed(6)}（不完整）`:'未完整估算');
};
const states={complete:'完成',error:'失败',cancelled:'取消',running:'进行中',interrupted:'中断',verified:'环境验收成功',blocked:'无法继续',limit:'达到预算'};
export function routerSummaryMarkup(summary){
  if(!summary?.enabled)return '';
  const strategyKeys=summary.strategies?.length?summary.strategies:['weighted'];
  const strategies=strategyKeys.map(key=>modelRoutingStrategyNames[key]||'配置策略').join(' / ');
  const decisionCalls=summary.decision_calls??0;
  const auxiliary=Math.max(0,(summary.auxiliary_calls??0)-decisionCalls);
  const metadata=[strategies,`其他辅助请求 ${auxiliary} 次`];
  if(summary.seeds?.length&&strategyKeys.some(key=>key!=='priority')){
    metadata.push(`记录种子 ${esc(summary.seeds.join(' / '))}`);
  }
  const decisions=decisionCalls?`<p>决策模型请求 ${decisionCalls} 次 · ${money(summary.decision_cost)}</p>`:'';
  const targets=summary.targets.map(target=>{
    const percentages=(target.probabilities||[]).filter(Number.isFinite).map(value=>(value*100).toFixed(1)+'%');
    const share=Number.isFinite(target.fraction)?(target.fraction*100).toFixed(1)+'%':'—';
    const incomplete=target.usage_missing_calls?`<small>${target.usage_missing_calls} 次用量不完整</small>`:'';
    return `<tr><td>${esc(target.model)}<small>${esc(target.target_id)}</small></td><td>${percentages.join(' / ')||'—'}</td><td>${target.calls} / ${share}</td><td>${target.completed} / ${target.failed} / ${target.cancelled}</td><td>${count(target.input_tokens)} / ${count(target.output_tokens)}${incomplete}</td><td>${sec(target.inference_s)}</td><td>${money(target.cost)}</td></tr>`;
  });
  return `<section class="router-summary"><h4>模型路由 / ${summary.calls} 次主要请求</h4><p>${metadata.join(' · ')}</p>${decisions}<div class="trace-table-scroll"><table><thead><tr><th>目标模型</th><th>加权概率</th><th>请求 / 实际占比</th><th>完成 / 失败 / 取消</th><th>输入 / 输出 Token</th><th>请求耗时</th><th>API 费用估算</th></tr></thead><tbody>${targets.join('')}</tbody></table></div><p class="trace-note">目标请求占比计入失败与取消请求。决策模型调用单独统计。</p></section>`;
}
export function traceMarkup(trace,{compact=false}={}){
  if(!trace?.spans?.length&&!trace?.model_rows?.length)return '<p class="trace-note">暂无可用的调用时间记录；历史未采集的阶段不会补造。</p>';
  const start=trace.view_start_s??0,end=trace.view_end_s??trace.duration_s,duration=Math.max(end-start,.001);
  const rows=[];
  for(const group of traceGroups(trace.spans,trace.model_rows)){
    const {lane:key,label}=group;
    const tracks=[];
    for(const span of group.spans.filter(s=>s.end_s>=start&&s.start_s<=end).sort((a,b)=>a.start_s-b.start_s || String(a.id).localeCompare(String(b.id)))){
      let track=tracks.find(t=>t.at(-1).end_s<=span.start_s);if(!track){track=[];tracks.push(track);}track.push(span);
    }
    const bars=tracks.map(track=>`<div class="trace-track">${track.map(s=>{const left=Math.max(start,s.start_s),right=Math.min(end,s.end_s),width=100*(right-left)/duration;return `<button type="button" class="trace-block trace-${key} ${['error','cancelled','interrupted'].includes(s.status)?'trace-error':''}" data-span="${esc(s.id)}" data-state="${esc(s.status)}" data-narrow="${width<5}" data-trace-left="${100*(left-start)/duration}" data-trace-width="${Math.max(.15,width)}" title="${esc(`${roundLabel(s)} / ${s.label} / ${sec(s.duration_s)} / ${states[s.status]||s.status} · 点击查看对应记录`)}" aria-label="${esc(`${roundLabel(s)} / ${s.label} / ${sec(s.duration_s)} / ${states[s.status]||s.status}`)}"><span>${esc(key==='model'?`${roundLabel(s)} · ${sec(s.duration_s)}`:s.label)}</span></button>`;}).join('')}</div>`).join('');
    rows.push(`<div class="trace-lane" data-lane="${key}"${key==='model'?` data-model="${esc(label)}" data-model-tone="${group.tone}"`:''}><strong title="${esc(label)}">${esc(label)}${key==='model'?`<small>${group.count} 次请求${tracks.length>1?' · 含重叠请求':''}</small>`:''}</strong><div class="trace-lane-tracks">${bars||'<div class="trace-track trace-track-empty">此范围暂无请求</div>'}</div></div>`);
  }
  const timingNote=`墙钟时间（含网络与排队） ${trace.phase_timing_available?'':'本记录未采集环境阶段耗时。'}`;
  const axisTime=value=>`${value.toFixed(duration<.01?4:duration<1?3:2)} s`;
  return `<div class="trace-axis"${compact?` title="${esc(timingNote)}" aria-label="${esc(timingNote)}"`:''}><span>${axisTime(start)}</span><span>${axisTime(start+duration/2)}</span><span>${axisTime(end)}</span></div>${rows.join('')}${compact?'':`<p class="trace-note">${timingNote}</p>`}`;
}
export function renderExecutionTrace(root,data,{compact=false,onActivate}={}){
  const spans=data.execution_trace?.spans||[];
  if(!root.querySelector('.execution-trace'))root.innerHTML=`<div class="router-trace-summary"></div><section class="execution-trace"><div class="trace-heading">${compact?'':'<h4>模型—工具调用时间线</h4>'}<label>显示范围<select class="trace-round"></select></label></div><div class="trace-view-switch" role="group" aria-label="时间线展示方式"><button type="button" data-trace-view="calls">调用明细</button><button type="button" data-trace-view="time">时间总览</button></div><div class="trace-calls"><div class="trace-call-filters" role="group" aria-label="调用类型"></div><div class="trace-call-list" role="list" aria-label="按开始时间排列的调用"></div><p class="trace-calls-empty" hidden>当前范围内暂无此类调用。</p><div class="trace-call-pagination"><span></span><button type="button" data-trace-page="prev" aria-label="上一页调用">上一页</button><button type="button" data-trace-page="next" aria-label="下一页调用">下一页</button><button type="button" data-trace-page="latest">最新调用</button></div></div><div class="trace-chart" hidden></div><div class="trace-detail" role="status"></div></section>`;
  root.classList.toggle('trace-compact',compact);
  root.querySelector('.router-trace-summary').innerHTML=routerSummaryMarkup(data.probability_router);
  const select=root.querySelector('.trace-round'),options=`<option value="">整次实验</option>${[...new Set(spans.map(s=>s.round).filter(n=>n>0))].sort((a,b)=>a-b).map(n=>`<option value="${n}">第 ${n} 轮</option>`).join('')}`;
  if(select._options!==options){select.innerHTML=options;select._options=options;select.value=root.dataset.roundFilter||'';}
  function detail(id){const s=spans.find(s=>s.id===id);if(!s)return;const details=root.querySelector('.trace-detail'),keepOpen=root.dataset.selected===id&&details.querySelector('.trace-identifiers')?.open;root.dataset.selected=id;details.hidden=false;
    const markup=`<strong>${esc(s.label)} / ${roundLabel(s)} / ${esc(states[s.status]||s.status)}</strong><p>${sec(s.start_s)} → ${sec(s.end_s)} / 耗时 ${sec(s.duration_s)}</p>${s.call_id?`<p>输入 ${count(s.input_tokens)} / 输出 ${count(s.output_tokens)} tokens / ${money(s.cost)}${s.target_id?' / Router '+esc(s.target_id):''}</p>`:''}${s.error?`<p class="config-error">${esc(s.error)}</p>`:''}<details class="trace-identifiers"><summary>关联标识</summary><p>${esc(s.call_id||s.id)}</p></details>`;
    if(details._traceMarkup!==markup){details.innerHTML=markup;details._traceMarkup=markup;if(keepOpen)details.querySelector('.trace-identifiers').open=true;}
    root.querySelectorAll('[data-span],[data-call-span]').forEach(b=>b.setAttribute('aria-pressed',String((b.dataset.span??b.dataset.callSpan)===id)));
    const zoomSelected=root.querySelector('[data-zoom=selected]');if(zoomSelected)zoomSelected.disabled=false;
  }
  function activate(id){detail(id);const span=spans.find(s=>s.id===id);if(span)onActivate?.(span);}
  const chart=root.querySelector('.trace-chart'),calls=root.querySelector('.trace-calls'),list=root.querySelector('.trace-call-list');
  const lanes=[['all','全部'],['model','模型'],['tool','工具'],['environment','环境'],['session','会话']];
  const duration=value=>Number.isFinite(value)&&value>0&&value<1?`${Number((value*1000).toPrecision(3))} ms`:sec(value);
  const pageSize=8;
  function filteredSpans(){return select.value?spans.filter(s=>String(s.round)===select.value):spans;}
  function showView(view){
    root.dataset.traceView=view==='time'?'time':'calls';
    chart.hidden=root.dataset.traceView!=='time';calls.hidden=!chart.hidden;
    root.querySelectorAll('[data-trace-view]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.traceView===root.dataset.traceView)));
  }
  const filters=root.querySelector('.trace-call-filters');
  if(!filters.children.length)for(const [key] of lanes){const button=root.ownerDocument.createElement('button');button.type='button';button.dataset.traceLane=key;filters.append(button);}
  function drawCalls(){
    const filtered=filteredSpans(),lane=root.dataset.traceLane||'all';
    const ordered=filtered.filter(span=>lane==='all'||span.lane===lane).sort((a,b)=>a.start_s-b.start_s);
    const pages=Math.max(1,Math.ceil(ordered.length/pageSize));
    const page=Math.min(Math.max(0,Number(root.dataset.tracePage)||0),pages-1);root.dataset.tracePage=String(page);
    for(const button of filters.children){const key=button.dataset.traceLane,count=key==='all'?filtered.length:filtered.filter(s=>s.lane===key).length;
      const text=`${lanes.find(([name])=>name===key)[1]} ${count}`;if(button.textContent!==text)button.textContent=text;
      button.setAttribute('aria-pressed',String(key===lane));button.disabled=count===0&&key!=='all';button.hidden=key==='session'&&count===0;
      button.onclick=()=>{root.dataset.traceLane=key;root.dataset.tracePage='0';drawCalls();};
    }
    const prior=new Map([...list.children].map(node=>[node.dataset.callId,node]));
    const visible=ordered.slice(page*pageSize,(page+1)*pageSize);
    visible.forEach((span,index)=>{
      let item=prior.get(String(span.id));prior.delete(String(span.id));
      if(!item){item=root.ownerDocument.createElement('div');item.setAttribute('role','listitem');item.dataset.callId=String(span.id);item.innerHTML='<button type="button" class="trace-call-row"></button>';}
      const button=item.firstElementChild,laneLabel=lanes.find(([key])=>key===span.lane)?.[1]||'阶段';
      const markup=`<span class="trace-call-kind" data-lane="${esc(span.lane)}">${laneLabel}</span><span class="trace-call-name"><strong>${esc(span.label)}</strong><small>${esc(roundLabel(span))} · ${esc(states[span.status]||span.status||'未记录')}</small></span><span class="trace-call-timing"><strong>${duration(span.duration_s)}</strong><small>开始 ${sec(span.start_s)}</small></span>`;
      if(button._traceMarkup!==markup){button.innerHTML=markup;button._traceMarkup=markup;}
      button.dataset.callSpan=span.id;button.dataset.state=span.status;button.setAttribute('aria-pressed',String(root.dataset.selected===span.id));
      button.onclick=()=>activate(span.id);button.onfocus=()=>detail(span.id);
      // Keep the row node and keyboard focus stable during background polling.
      if(list.children[index]!==item)list.insertBefore(item,list.children[index]||null);
    });
    for(const item of prior.values())item.remove();
    root.querySelector('.trace-calls-empty').hidden=ordered.length>0;
    root.querySelector('.trace-call-pagination>span').textContent=ordered.length?`${page*pageSize+1}–${Math.min((page+1)*pageSize,ordered.length)} / ${ordered.length} 次调用`:'0 次调用';
    root.querySelector('[data-trace-page=prev]').disabled=page===0;
    root.querySelector('[data-trace-page=next]').disabled=page===pages-1;
    root.querySelector('[data-trace-page=latest]').disabled=page===pages-1;
  }
  root.querySelectorAll('[data-trace-view]').forEach(button=>button.onclick=()=>showView(button.dataset.traceView));
  root.querySelector('[data-trace-page=prev]').onclick=()=>{root.dataset.tracePage=String(Number(root.dataset.tracePage)-1);drawCalls();};
  root.querySelector('[data-trace-page=next]').onclick=()=>{root.dataset.tracePage=String(Number(root.dataset.tracePage)+1);drawCalls();};
  root.querySelector('[data-trace-page=latest]').onclick=()=>{root.dataset.tracePage=String(Math.ceil(spans.length/pageSize));drawCalls();};
  function draw(){root.dataset.roundFilter=select.value;const filtered=select.value?spans.filter(s=>String(s.round)===select.value):spans;
    updateTraceZoom(chart,{...data.execution_trace,spans:filtered,model_rows:traceModels(spans),...(select.value&&filtered.length?{view_start_s:Math.min(...filtered.map(s=>s.start_s)),view_end_s:Math.max(...filtered.map(s=>s.end_s))}:{})},{
      scope:JSON.stringify([data.run_id||data.execution_trace?.run_id||'',select.value]),selected:()=>root.dataset.selected,
      markup:trace=>traceMarkup(trace,{compact}),onRender:(plot,{replaced,focus})=>{
        plot.querySelectorAll('[data-span]').forEach(b=>{b.onclick=()=>activate(b.dataset.span);b.onpointerenter=()=>detail(b.dataset.span);b.onfocus=()=>detail(b.dataset.span);b.setAttribute('aria-pressed',String(b.dataset.span===root.dataset.selected));if(replaced&&b.dataset.span===focus)b.focus({preventScroll:true});});
      }
    });
    if(filtered.some(s=>s.id===root.dataset.selected))detail(root.dataset.selected);
    else {const details=root.querySelector('.trace-detail');details.textContent=compact?'':'选择一条调用查看详细信息。';delete details._traceMarkup;details.hidden=compact;}
    drawCalls();showView(root.dataset.traceView);
  }
  select.onchange=()=>{root.dataset.tracePage='0';draw();};draw();
}
