import {labCostsFor,referenceCostMoney,renderLabCostMetric,resolveAttemptCost} from './lab_costs.js';
import {addMoney,emptyMoney,moneyEntry,officialPriceUrl,showMoney} from './lab_price_display.js';
import {referenceExchangeRate} from './currency_display.js';
import {evidenceStatus} from './lab_evidence.js';
import {attemptSeedLabel} from './lab_repeat_labels.js';
import {createLabTaskCharts} from './lab_task_charts.js';
import {taskTokens} from './lab_task_tokens.js';

const finite=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0;
const ended=new Set(['completed','failed','timed_out','blocked','cancelled','interrupted']);
const active=new Set(['running','loading','queued','waiting_resource','cancelling','submitting']);
const valid=item=>item.evaluation_valid===true&&typeof item.success==='boolean';
const taskName=item=>item.name||String(item.task_id||item.key||'未命名任务').replaceAll('_',' ');
const taskKey=item=>item.key||item.task_id;
const matrixTaskKey=item=>taskKey(item)?`task:${taskKey(item)}`:`attempt:${item.index}`;
const percent=value=>value==null?'—':`${(value*100).toFixed(1)}%`;
const count=value=>finite(value)?value.toLocaleString('zh-CN'):'未记录';
export const statisticsDuration=value=>!finite(value)?'—':value<60?`${value.toFixed(1)} 秒`:value<3600?`${Math.floor(value/60)} 分 ${Math.floor(value%60)} 秒`:`${Math.floor(value/3600)} 小时 ${Math.floor(value%3600/60)} 分`;
function resources(attempts){
 const seen=new Set();return attempts.flatMap(item=>[...(Array.isArray(item.previous_attempts)?item.previous_attempts:[]).map(old=>({...old,method_id:old.method_id??item.method_id})),item]).filter(item=>{
  if(!item.run_id&&!item.started_at&&['not_run','blocked'].includes(item.status||'not_run'))return false;
  if(item.run_id){if(seen.has(item.run_id))return false;seen.add(item.run_id);}return true;
 });
}
export function statisticsCost(attempts,snapshot){
 let known=0,incomplete=0,reference=0,rich=false;
 const money=emptyMoney(),referenceMoney=emptyMoney(),sources=new Set();
 const display={money,referenceMoney,official:{calls:0,bounded:0},calls:0,storedCalls:0,priced:0,missing:0,pending:0,unsettled:0,
  referenceCalls:0,rateEstimates:0,referenceConfiguredEstimates:0,partial:0,missingUsage:0,missingPrice:0,sessionOnly:0,knownQuotes:0,ranged:0,reported:0,publicEstimates:0,serviceEstimates:0,configuredEstimates:0,modelReferences:0,tokenPlanCalls:0,tokenPlanUsageCalls:0};
 for(const item of resources(attempts)){
  const summary=snapshot?.runs?.[item.run_id]?.summary;
  const {stored,saved,live,useLive,reference:estimate,observedReference:shownReference}=resolveAttemptCost(item,summary,active.has(item.status));
  if(estimate){
   const referenceCalls=shownReference?summary.referenceCalls:stored.reference_calls||1;
   reference++;rich=true;
   addMoney(referenceMoney,estimate);
   display.referenceCalls+=referenceCalls;
   display.modelReferences+=shownReference?summary.modelReferences||0:stored.evidence_type==='public_model_reference'?referenceCalls:0;
   display.rateEstimates+=shownReference?summary.rateEstimates||0:0;
   display.referenceConfiguredEstimates+=shownReference?summary.referenceConfiguredEstimates||0:0;
  }
  for(const source of summary?.sources||[])sources.add(source);
  const archivedSource=officialPriceUrl(stored.source_url||stored.pricing?.source_url);if(archivedSource)sources.add(archivedSource);
  display.tokenPlanCalls+=summary?.tokenPlanCalls||0;
  display.tokenPlanUsageCalls+=summary?.tokenPlanUsageCalls||0;
  if(useLive||(!saved&&summary)){
   if(live){addMoney(money,live);known++;}
   const subscriptionOnly=summary.tokenPlanCalls>0&&summary.tokenPlanCalls===summary.calls;
    if((!live&&!subscriptionOnly)||summary.missing||summary.pending)incomplete++;
   for(const key of ['calls','priced','missing','partial','missingUsage','missingPrice','sessionOnly','knownQuotes','ranged','reported','publicEstimates','serviceEstimates','configuredEstimates'])
    display[key]+=summary[key]||0;
   display[active.has(item.status)?'pending':'unsettled']+=summary.pending||0;
   display.storedCalls+=summary.storedCalls??summary.priced??0;
   display.official.calls+=summary.official?.calls||0;display.official.bounded+=summary.official?.bounded||0;
   if(summary.money||summary.referenceMoney)rich=true;
  }else if(saved){
   addMoney(money,saved);known++;
   display.storedCalls+=stored.total_calls??1;display.priced+=stored.priced_calls??1;display.calls+=stored.total_calls??1;
   if(stored.status!=='complete'){incomplete++;display.partial++;display.missing++;}
   if(stored.evidence_type==='provider_reported_charge')display.reported+=stored.total_calls??1;
   if(stored.evidence_type==='price_estimate')display.publicEstimates+=stored.total_calls??1;
   if(stored.evidence_type==='service_published_estimate')display.serviceEstimates+=stored.total_calls??1;
   if(saved.cnyHigh>0||saved.usdHigh>saved.usdLow||stored.evidence_type)rich=true;
  }else incomplete++;
 }
 const amount=known?money.usdLow+money.convertCnyLow/referenceExchangeRate.rate:null;
 const result={amount,known,incomplete,reference};
 if(rich){display.amount=amount??0;display.sources=[...sources];result.display=display;}
 return result;
}
function sampleStats(rows){
 const accepted=rows.filter(valid),timed=accepted.filter(row=>finite(row.elapsed_s)),passed=accepted.filter(row=>row.success).length;
 return {valid:accepted.length,passed,rate:accepted.length?passed/accepted.length:null,meanTime:timed.length?timed.reduce((s,row)=>s+row.elapsed_s,0)/timed.length:null,timed:timed.length};
}

function matrixRows(attempts,methods,shared){
 const rows=new Map();
 for(const item of attempts){
  const id=matrixTaskKey(item),methodId=item.method_id??'';
  if(!rows.has(id))rows.set(id,{id,key:taskKey(item),name:taskName(item),cells:new Map(),common:0});
  const {cells}=rows.get(id);
  if(!cells.has(methodId))cells.set(methodId,[]);
  cells.get(methodId).push(item);
 }
 for(const sample of shared){
  const item=methods[0].samples.get(sample);
  rows.get(matrixTaskKey(item)).common++;
 }
 return [...rows.values()];
}

function matrixCellSummary(attempts){
 const states=new Map();
 for(const item of attempts){
  const state=evidenceStatus(item);
  if(!states.has(state.key))states.set(state.key,{...state,count:0});
  states.get(state.key).count++;
 }
 const evaluated=(states.get('passed')?.count||0)+(states.get('missed')?.count||0);
 return {evaluated,passed:states.get('passed')?.count||0,other:[...states.values()].filter(state=>!['passed','missed'].includes(state.key))};
}
export function labStatistics(job,snapshot){
 const attempts=(Array.isArray(job?.attempts)?job.attempts:[]).map((row,index)=>({...row,index}));
 const groups=new Map();
 for(const row of attempts){const id=row.method_id??'';if(!groups.has(id))groups.set(id,[]);groups.get(id).push(row);}
 const methods=[...groups].map(([id,rows],index)=>{
  const recipe=job.methods?.[id]?.recipe;
  const seen=new Map(),samples=new Map();
  for(const row of rows){
   // A retest can retain only a subset of the original repeat indices.
   // Legacy records without explicit indices retain occurrence-based pairing.
   const key=taskKey(row);if(!key||row.seed==null)continue;
   const pair=JSON.stringify([key,row.seed]),ordinal=(seen.get(pair)||0)+1;seen.set(pair,ordinal);
   const repeat=Number.isInteger(row.repeat_index)&&row.repeat_index>0?row.repeat_index:ordinal;
   const sample=JSON.stringify([key,row.seed,repeat]);
   samples.set(sample,samples.has(sample)?null:row);
  }
  return {id,order:index+1,name:recipe?.name||job.methods?.[id]?.name||'历史方法',rows,samples,
   seeds:[...new Set(rows.map(row=>row.seed).filter(seed=>seed!=null))],tasks:new Set(rows.map(taskKey).filter(Boolean)).size,
   planned:rows.length,done:rows.filter(row=>ended.has(evidenceStatus(row).status)).length,...sampleStats(rows),
   cost:statisticsCost(rows,snapshot?.jobId===job.id?snapshot:null)};
 });
 const shared=methods.length>1?[...methods[0].samples.keys()].filter(key=>methods.every(method=>valid(method.samples.get(key)||{}))):[];
 for(const method of methods)method.common=sampleStats(shared.map(key=>method.samples.get(key)));
 const samePlan=methods.length>1&&methods[0].samples.size===methods[0].planned&&methods.every(method=>method.samples.size===method.planned&&method.planned===methods[0].planned&&[...methods[0].samples.keys()].every(key=>method.samples.has(key)));
 const cost=statisticsCost(attempts,snapshot?.jobId===job?.id?snapshot:null),aggregate=job?.aggregate||{};
 // Older records can carry a saved aggregate without per-attempt billing.
 if(cost.amount==null&&finite(aggregate.cost_known_usd)&&(aggregate.cost_known_attempts>0||aggregate.cost_complete===true)){
  cost.amount=aggregate.cost_known_usd;cost.known=aggregate.cost_known_attempts||0;
  cost.incomplete=finite(aggregate.cost_unknown_attempts)?aggregate.cost_unknown_attempts:cost.incomplete;
 }
 const elapsedRows=resources(attempts).filter(row=>finite(row.elapsed_s));
 return {methods,attempts,matrixRows:matrixRows(attempts,methods,shared),...sampleStats(attempts),planned:attempts.length,seeds:[...new Set(attempts.map(row=>row.seed).filter(seed=>seed!=null))],shared:shared.length,samePlan,cost,
  elapsed:finite(aggregate.elapsed_s)?aggregate.elapsed_s:elapsedRows.length?elapsedRows.reduce((sum,row)=>sum+row.elapsed_s,0):null,
  finalRate:finite(aggregate.final_success_rate)?aggregate.final_success_rate:null,
  calls:aggregate.request_records?.known,tokens:aggregate.tokens?.total_tokens?.known,
  callGaps:aggregate.request_records?.missing_attempts,tokenGaps:aggregate.tokens?.total_tokens?.missing_attempts};
}

export function createLabStatistics(host){
 const doc=host.ownerDocument,win=doc.defaultView,el=(tag,text,cls)=>{const node=doc.createElement(tag);if(text!=null)node.textContent=text;if(cls)node.className=cls;return node;};
 const root=el('section',null,'lab-statistics');root.hidden=true;host.prepend(root);
 root.innerHTML=`<header class="statistics-head"><div><h3>结果概览</h3><p data-stats="identity"></p></div><button type="button" data-stats="definitions">统计口径 <span aria-hidden="true">↗</span></button></header>
 <div class="statistics-kpis">
 <div><span>有效验收成功率</span><strong data-stats="rate"></strong><small data-stats="rate-note"></small></div>
 <div><span>有效验收覆盖</span><strong data-stats="coverage"></strong><small data-stats="coverage-note"></small></div>
 <div class="statistics-cost"><div><span data-stats="cost-caption">已知累计费用</span><span data-currency-controls="statistics-total"></span></div><strong data-stats="cost"></strong><small data-stats="cost-note"></small></div>
 <div><span>累计执行时间</span><strong data-stats="elapsed"></strong><small>包含续测前的执行时间</small></div></div>
 <section class="statistics-comparison" aria-label="方法对比"><div class="statistics-section-head"><div><h3>方法对比</h3><p data-stats="comparison-caption"></p></div><label class="statistics-scope">对比范围<select aria-label="方法对比范围"><option value="all">所有有效验收</option><option value="common">共同有效样本</option></select></label></div>
 <p class="statistics-comparison-note" data-stats="comparison-note"></p>
 <div class="statistics-table-wrap"><table class="statistics-method-table"><thead><tr><th scope="col">方法</th><th scope="col">验收成功率</th><th scope="col">有效 / 计划</th><th scope="col">平均耗时</th><th scope="col">明细</th></tr></thead><tbody></tbody></table></div>
 <p class="statistics-empty" data-stats="empty" hidden>尚无可统计的方法与执行记录。</p><div class="statistics-pagination"><span data-stats="range"></span><button type="button" data-stats="prev">上一页</button><button type="button" data-stats="next">下一页</button></div></section>
 <div class="statistics-task-chart-slot"></div>
 <details class="statistics-matrix" hidden>
 <summary><span class="statistics-matrix-title">任务结果矩阵<span data-stats="matrix-count"></span></span><span aria-hidden="true" class="statistics-matrix-chevron"></span></summary>
 <div class="statistics-matrix-content">
 <div class="statistics-matrix-toolbar"><p data-stats="matrix-note"></p><input type="search" aria-label="搜索矩阵任务" placeholder="搜索任务"></div>
 <div class="statistics-table-wrap statistics-matrix-wrap" role="region" aria-label="按任务与方法查看结果" tabindex="0"><table class="statistics-matrix-table" aria-label="任务结果矩阵"><thead><tr><th scope="col">任务</th></tr></thead><tbody></tbody></table></div>
 <p class="statistics-empty" data-stats="matrix-empty" hidden>没有匹配的任务。</p>
 <div class="statistics-pagination"><span data-stats="matrix-range"></span><button type="button" data-stats="matrix-prev">上一页</button><button type="button" data-stats="matrix-next">下一页</button></div>
 </div></details>
 <section class="statistics-usage-slot" aria-label="调用与用量"></section>`;
 const charts=createLabTaskCharts(root.querySelector('.statistics-task-chart-slot'));
 const dialog=el('dialog',null,'statistics-dialog');dialog.id='statistics-detail';dialog.setAttribute('aria-labelledby','statistics-detail-title');dialog.hidden=true;root.append(dialog);
 dialog.innerHTML=`<div class="statistics-dialog-head"><div><span class="statistics-eyebrow" data-stats="dialog-caption"></span><h4 id="statistics-detail-title" tabindex="-1" autofocus></h4></div><button type="button" data-stats="close" aria-label="关闭统计详情" title="关闭（Esc）">×</button></div>
 <div class="statistics-dialog-body"><section data-statistics-panel="method" hidden><div class="statistics-method-kpis"></div><p class="statistics-method-note"></p><div class="statistics-detail-filter" hidden><span></span><button type="button">查看全部任务</button></div><div class="statistics-detail-toolbar"><input type="search" aria-label="搜索方法任务" placeholder="搜索任务或种子"><select aria-label="方法任务状态"><option value="all">全部状态</option><option value="passed">已通过</option><option value="missed">未通过</option><option value="timed_out">达到时限</option><option value="failed">运行异常</option><option value="blocked">条件不足</option><option value="active">进行中</option><option value="not_run">未运行</option><option value="stopped">已停止</option><option value="unverified">未验收</option></select></div>
 <div class="statistics-table-wrap"><table class="statistics-attempt-table"><thead><tr><th scope="col">任务 / 种子</th><th scope="col">结果</th><th scope="col">耗时</th><th scope="col">运行记录</th></tr></thead><tbody></tbody></table></div><p class="statistics-empty" data-stats="detail-empty" hidden>没有符合条件的任务。</p><div class="statistics-pagination"><span data-stats="detail-range"></span><button type="button" data-stats="detail-prev">上一页</button><button type="button" data-stats="detail-next">下一页</button></div></section>
 <section data-statistics-panel="definitions" hidden><dl class="statistics-definitions">
 <div><dt>有效验收成功率</dt><dd>成功次数 ÷ 返回明确成功或失败结果的有效验收次数。没有有效验收时显示“—”，不计为 0%。</dd></div>
 <div><dt>最终成功率</dt><dd data-stats="final-rate"></dd></div>
 <div><dt>共同有效样本</dt><dd>仅比较所有方法均已有效验收的同一任务、同一种子及对应重复次数。缺少任务或种子标识的记录不参与配对。</dd></div>
 <div><dt>平均耗时</dt><dd>仅统计当前对比范围内，有效验收且记录了耗时的执行。未获得明确验收结果的执行不计入该均值。</dd></div>
 <div><dt>费用与累计时间</dt><dd>包含续测前的执行记录。费用仅累计已记录的已知金额；未返回费用的调用不会按免费计算，订阅等价参考价不计为实际费用。</dd><dd data-stats="cost-detail"></dd></div>
 <div><dt>测评协议</dt><dd data-stats="protocol"></dd></div></dl>
 <details class="statistics-saved-summary"><summary>查看保存的测评汇总</summary><div class="statistics-summary-slot"></div><div class="statistics-benchmark-slot"></div></details></section></div>`;
 const q=name=>root.querySelector(`[data-stats="${name}"]`),set=(node,value)=>{const text=String(value??'—');if(node.textContent!==text)node.textContent=text;};
 const tbody=root.querySelector('.statistics-method-table tbody'),scope=root.querySelector('.statistics-scope select'),detailBody=dialog.querySelector('.statistics-attempt-table tbody'),search=dialog.querySelector('input'),status=dialog.querySelector('select');
 const matrix=root.querySelector('.statistics-matrix'),matrixSearch=matrix.querySelector('input'),matrixHead=matrix.querySelector('thead tr'),matrixBody=matrix.querySelector('tbody');
 const detailFilter=dialog.querySelector('.statistics-detail-filter'),matrixPageSize=8;
 let job=null,model=null,jobId=null,page=0,detailPage=0,matrixPage=0,mode=null,methodId=null,detailTask=null,returnFocus=null,anchor=null;
 const amount=(node,value)=>{
  const money=value.display?.money?.entries?value.display.money:moneyEntry(value.amount,value.amount,null,null)||referenceCostMoney(value.display);
  if(!showMoney(node,money))set(node,value.display?.tokenPlanCalls===value.display?.calls&&value.display?.tokenPlanCalls?'Token Plan 套餐':'待确认');
 };
 function show(next,id=null,task=null){
  if(!model)return;const opening=dialog.hidden;
  if(opening){returnFocus=doc.activeElement;const row=returnFocus?.closest?.('.statistics-method-table tr,.statistics-matrix-table tr')||returnFocus,scroller=host.closest('main');anchor=row?.getBoundingClientRect&&scroller?{node:row,top:row.getBoundingClientRect().top,scroller}:null;}
  mode=next;methodId=id;detailTask=task;detailPage=0;search.value='';status.value='all';
  for(const panel of dialog.querySelectorAll('[data-statistics-panel]'))panel.hidden=panel.dataset.statisticsPanel!==mode;
  q('dialog-caption').textContent=mode==='method'?'方法结果':'指标说明';
  q('definitions').setAttribute('aria-expanded',String(mode==='definitions'));
  dialog.hidden=false;if(opening){if(dialog.showModal)dialog.showModal();else dialog.setAttribute('open','');}
  drawDetail();for(const button of tbody.querySelectorAll('button'))button.setAttribute('aria-expanded',String(button.closest('tr').dataset.methodId===methodId));dialog.querySelector('h4').focus?.({preventScroll:true});restorePosition();
 }
 function restorePosition(saved=anchor){if(saved?.node.isConnected&&saved.scroller.isConnected)saved.scroller.scrollTop+=saved.node.getBoundingClientRect().top-saved.top;}
 function close(restore=true){
  if(dialog.hidden)return;const saved=anchor;dialog.hidden=true;
  if(dialog.close)dialog.close();else dialog.removeAttribute('open');
  if(restore&&returnFocus?.isConnected)returnFocus.focus?.({preventScroll:true});returnFocus=null;anchor=null;mode=null;methodId=null;detailTask=null;
  q('definitions').setAttribute('aria-expanded','false');
  for(const button of tbody.querySelectorAll('button'))button.setAttribute('aria-expanded','false');
  if(restore){restorePosition(saved);const path=win.location?.hash;win.requestAnimationFrame?.(()=>{if(root.isConnected&&dialog.hidden&&win.location?.hash===path)restorePosition(saved);});}
 }
 function arrange(){
  const slots=[['lab-job-summary','.statistics-summary-slot'],['lab-benchmark-chart','.statistics-benchmark-slot'],['lab-call-chart','.statistics-usage-slot']];
  for(const [id,selector] of slots){const node=doc.getElementById(id),target=root.hidden?host:root.querySelector(selector);if(node&&node.parentElement!==target)target.append(node);}
 }
 function drawMethods(){
  if(!model)return;const methods=model.methods;page=Math.min(page,Math.max(0,Math.ceil(methods.length/6)-1));
  const common=scope.value==='common',visible=methods.slice(page*6,page*6+6),before=new Map([...tbody.children].map(node=>[node.dataset.methodId,node]));
  for(const [index,method] of visible.entries()){
   let row=before.get(method.id);before.delete(method.id);const stats=common?method.common:method;
   if(!row){row=el('tr');row.dataset.methodId=method.id;row.innerHTML='<td><span class="statistics-method-number"></span><strong></strong><small></small></td><td><div class="statistics-rate"><strong></strong><div><span></span></div><small></small></div></td><td class="statistics-samples"></td><td class="statistics-time"></td><td><button type="button" aria-haspopup="dialog">明细 <span aria-hidden="true">↗</span></button></td>';row.querySelector('button').addEventListener('click',()=>show('method',method.id));}
   set(row.querySelector('.statistics-method-number'),String(method.order).padStart(2,'0'));set(row.querySelector('td>strong'),method.name);row.querySelector('td>strong').title=method.name;
   set(row.querySelector('small'),`${method.tasks} 项任务 · ${method.seeds.length} 个种子`);
   set(row.querySelector('.statistics-rate strong'),percent(stats.rate));row.querySelector('.statistics-rate').dataset.empty=String(stats.rate==null);
   set(row.querySelector('.statistics-rate small'),stats.valid?`${stats.passed} 次通过`:'暂无有效验收');
   row.querySelector('.statistics-rate>div>span').style.width=`${stats.rate==null?0:Math.max(0,Math.min(100,stats.rate*100))}%`;
   row.querySelector('.statistics-rate').setAttribute('aria-label',stats.rate==null?'尚无有效验收':`${stats.passed} 次成功，共 ${stats.valid} 次有效验收`);
   set(row.querySelector('.statistics-samples'),`${stats.valid} / ${method.planned}`);set(row.querySelector('.statistics-time'),statisticsDuration(stats.meanTime));
   row.querySelector('.statistics-time').title=`${stats.timed} 次有计时的有效验收`;
   row.querySelector('button').setAttribute('aria-label',`查看方法 ${method.order}：${method.name} 的明细`);row.querySelector('button').setAttribute('aria-controls',dialog.id);row.querySelector('button').setAttribute('aria-expanded',String(!dialog.hidden&&methodId===method.id));
   if(tbody.children[index]!==row)tbody.insertBefore(row,tbody.children[index]||null);
  }
  for(const row of before.values())row.remove();q('empty').hidden=methods.length>0;
  root.querySelector('.statistics-scope').hidden=methods.length<2;
  set(q('comparison-caption'),methods.length<2?'本次测评的方法实测结果':'同一份计划中，不同配置方法的实测结果');
  set(q('comparison-note'),common?model.shared?`当前比较 ${model.shared} 组共同有效样本；平均耗时使用相同样本。`:'尚无所有方法都已有效验收的共同样本。':methods.length<2?'成功次数与有效验收数一起查看；未完成任务不计入成功率分母。':!model.samePlan?'各方法的任务或种子范围不同，可切换到共同有效样本比较。':new Set(methods.map(m=>m.valid)).size>1?'各方法的有效验收数量不同，当前为阶段性结果；可切换到共同有效样本。':'成功率基于已有效验收的任务；请结合样本数比较。');
  root.querySelector('.statistics-comparison .statistics-pagination').hidden=methods.length<=6;
  set(q('range'),`${page*6+1}–${Math.min(page*6+6,methods.length)} / ${methods.length} 种方法`);q('prev').disabled=page===0;q('next').disabled=(page+1)*6>=methods.length;
 }
 function drawMatrix(){
  if(!model)return;
  const {matrixRows:tasks,methods}=model;
  matrix.hidden=!tasks.length;
  set(q('matrix-count'),`${tasks.length} 项任务 · ${methods.length} 种方法`);
  if(matrix.hidden||!matrix.open)return;
  const query=matrixSearch.value.trim().toLocaleLowerCase();
  const rows=query?tasks.filter(task=>`${task.name} ${task.key??''}`.toLocaleLowerCase().includes(query)):tasks;
  matrixPage=Math.min(matrixPage,Math.max(0,Math.ceil(rows.length/matrixPageSize)-1));
  const start=matrixPage*matrixPageSize,end=Math.min(start+matrixPageSize,rows.length);
  const visible=rows.slice(start,end);
  matrix.querySelector('.statistics-matrix-wrap').hidden=!rows.length;
  q('matrix-empty').hidden=!!rows.length;
  matrix.querySelector('.statistics-pagination').hidden=rows.length<=matrixPageSize;
  set(q('matrix-range'),`${start+1}–${end} / ${rows.length} 项任务`);
  q('matrix-prev').disabled=matrixPage===0;q('matrix-next').disabled=end>=rows.length;
  set(q('matrix-note'),methods.length>1?'通过次数按有效验收计算。共同样本已匹配种子及重复次数。':'按任务查看每次测评结果，或选择结果查看详情。');
  const oldHeaders=new Map([...matrixHead.children].slice(1).map(node=>[node.dataset.methodId,node]));
  for(const [index,method] of methods.entries()){
   let header=oldHeaders.get(method.id);oldHeaders.delete(method.id);
   if(!header){header=el('th');header.scope='col';header.dataset.methodId=method.id;header.append(el('small'),el('strong'));}
   set(header.firstElementChild,`方法 ${String(method.order).padStart(2,'0')}`);
   set(header.lastElementChild,method.name);header.title=method.name;
   if(matrixHead.children[index+1]!==header)matrixHead.insertBefore(header,matrixHead.children[index+1]||null);
  }
  for(const header of oldHeaders.values())header.remove();

  const oldRows=new Map([...matrixBody.children].map(node=>[node.dataset.task,node]));
  for(const [position,task] of visible.entries()){
   let row=oldRows.get(task.id);oldRows.delete(task.id);
   if(!row){
    row=el('tr');row.dataset.task=task.id;const heading=el('th');heading.scope='row';
    heading.append(el('strong'),el('small'));row.append(heading);
   }
   set(row.children[0].firstElementChild,task.name);
   const common=row.children[0].lastElementChild;common.hidden=methods.length<2;
   set(common,`共同有效样本 ${task.common}`);
   const oldCells=new Map([...row.children].slice(1).map(node=>[node.dataset.methodId,node]));
   for(const [index,method] of methods.entries()){
    let cell=oldCells.get(method.id);oldCells.delete(method.id);
    if(!cell){
     cell=el('td');cell.dataset.methodId=method.id;
     const button=el('button',null,'statistics-matrix-cell');
     button.type='button';button.setAttribute('aria-haspopup','dialog');
     button.append(el('strong'),el('small'));cell.append(button,el('span','未纳入计划','statistics-matrix-unplanned'));
     button.addEventListener('click',()=>{
      const selected=model.matrixRows.find(item=>item.id===row.dataset.task);
      const selectedAttempts=selected?.cells.get(cell.dataset.methodId)||[];
      if(selectedAttempts.length===1){
       doc.dispatchEvent(new win.CustomEvent('tieract:evidence-timeline',{detail:{jobId,index:selectedAttempts[0].index}}));
      }else if(selectedAttempts.length>1){
       show('method',cell.dataset.methodId,selected);
      }
     });
    }
    const attempts=task.cells.get(method.id)||[];
    const button=cell.firstElementChild,unplanned=cell.lastElementChild;
    button.hidden=!attempts.length;unplanned.hidden=!!attempts.length;
    if(attempts.length){
     const item=attempts[0],state=evidenceStatus(item),summary=matrixCellSummary(attempts),single=attempts.length===1;
     const label=single?state.label:summary.evaluated?`${summary.passed} / ${summary.evaluated} 通过`:'暂无有效验收';
     const note=single?attemptSeedLabel(item):[`${attempts.length} 次计划`,...summary.other.map(status=>`${status.label} ${status.count}`)].join(' · ');
     button.dataset.state=single?state.key:'summary';
     button.setAttribute('aria-label',`查看${task.name}，方法 ${method.order} ${method.name}，${label}，${note}`);
     set(button.firstElementChild,label);set(button.lastElementChild,note);
    }
    if(row.children[index+1]!==cell)row.insertBefore(cell,row.children[index+1]||null);
   }
   for(const cell of oldCells.values())cell.remove();
   if(matrixBody.children[position]!==row)matrixBody.insertBefore(row,matrixBody.children[position]||null);
  }
  for(const row of oldRows.values())row.remove();
 }
 function drawDetail(){
  if(dialog.hidden||!model)return;
  if(mode==='definitions'){set(dialog.querySelector('h4'),'统计口径');return;}
  const method=model.methods.find(item=>item.id===methodId);if(!method){close(false);return;}
  set(dialog.querySelector('h4'),method.name);set(q('dialog-caption'),`方法 ${String(method.order).padStart(2,'0')} · ${method.tasks} 项任务 · ${method.seeds.length} 个种子`);
  const metrics=dialog.querySelector('.statistics-method-kpis');
  if(!metrics.children.length)for(const label of ['有效验收','成功次数','平均耗时','已知费用']){const cell=el('div');cell.append(el('span',label),el('strong'));metrics.append(cell);}
  [method.valid,method.passed,statisticsDuration(method.meanTime)].forEach((value,i)=>set(metrics.children[i].querySelector('strong'),value));
  const methodBilling=method.cost.display;
  const estimateOnly=!methodBilling?.money?.entries&&referenceCostMoney(methodBilling);
  set(metrics.children[3].querySelector('span'),estimateOnly?'费用估算':'已知费用');
  amount(metrics.children[3].querySelector('strong'),method.cost);
  set(dialog.querySelector('.statistics-method-note'),`此方法共计划执行 ${method.planned} 次。${method.cost.incomplete?` ${method.cost.incomplete} 次执行费用尚不完整。`:''}`);
  detailFilter.hidden=!detailTask;
  set(detailFilter.firstElementChild,detailTask?.name??'');
  const query=search.value.trim().toLowerCase(),rows=method.rows.filter(item=>(!detailTask||matrixTaskKey(item)===detailTask.id)&&(status.value==='all'||evidenceStatus(item).key===status.value)&&(!query||`${taskName(item)} ${attemptSeedLabel(item)}`.toLowerCase().includes(query)));
  detailPage=Math.min(detailPage,Math.max(0,Math.ceil(rows.length/8)-1));
  const visible=rows.slice(detailPage*8,detailPage*8+8),before=new Map([...detailBody.children].map(n=>[Number(n.dataset.attempt),n]));
  for(const [position,item] of visible.entries()){
   let row=before.get(item.index);before.delete(item.index);const state=evidenceStatus(item);
   if(!row){row=el('tr');row.dataset.attempt=String(item.index);row.innerHTML='<td><strong></strong><small></small></td><td><span class="monitor-badge"></span></td><td class="statistics-time"></td><td><button type="button" data-statistics-timeline>时间线 ↗</button><button type="button" data-statistics-result>结果 ↗</button><span class="statistics-no-record">尚无记录</span></td>';
    row.querySelector('[data-statistics-timeline]').addEventListener('click',()=>{const id=jobId;close(false);doc.dispatchEvent(new win.CustomEvent('tieract:evidence-timeline',{detail:{jobId:id,index:Number(row.dataset.attempt)}}));});
    row.querySelector('[data-statistics-result]').addEventListener('click',()=>{const run=model.attempts[Number(row.dataset.attempt)]?.run_id;if(run){close(false);win.dispatchEvent(new win.CustomEvent('embodiworks:open-result',{detail:{run_id:run}}));}});
   }
   set(row.querySelector('strong'),taskName(item));set(row.querySelector('small'),attemptSeedLabel(item));set(row.querySelector('.monitor-badge'),state.label);row.querySelector('.monitor-badge').dataset.tone=state.tone;set(row.querySelector('.statistics-time'),statisticsDuration(item.elapsed_s));
   for(const button of row.querySelectorAll('button'))button.hidden=!item.run_id;row.querySelector('.statistics-no-record').hidden=!!item.run_id;
   if(detailBody.children[position]!==row)detailBody.insertBefore(row,detailBody.children[position]||null);
  }
  for(const node of before.values())node.remove();q('detail-empty').hidden=rows.length>0;
  set(q('detail-range'),rows.length?`${detailPage*8+1}–${Math.min(detailPage*8+8,rows.length)} 项，共 ${rows.length} 项`:'0 项');q('detail-prev').disabled=detailPage===0;q('detail-next').disabled=(detailPage+1)*8>=rows.length;
 }
 function paint(){
  if(!job||root.hidden)return;
  const snapshot=labCostsFor(doc),currentSnapshot=snapshot?.jobId===job.id?snapshot:null;
  model=labStatistics(job,currentSnapshot);
  const engines={robodojo:'RoboDojo',mujoco:'MuJoCo',mujoco4:'MuJoCo 4',libero:'LIBERO',libero_pro:'LIBERO-Pro',robocasa365:'RoboCasa365',omnigibson:'BEHAVIOR'};
  const engine=job.spec?.backend||job.backend?.engine_id,benchmark=engines[engine]||engine||'当前测评';
  set(q('identity'),`${benchmark} · ${model.methods.length} 种方法 · ${model.seeds.length} 个种子${active.has(job.status)?' · 结果实时更新':''}`);
  set(q('rate'),percent(model.rate));set(q('rate-note'),model.valid?`${model.passed} 次成功 / ${model.valid} 次有效验收`:'尚未获得有效验收结果');
  set(q('coverage'),`${model.valid} / ${model.planned}`);set(q('coverage-note'),`${Math.max(0,model.planned-model.valid)} 次尚无明确验收结果`);
  const terminal=ended.has(job.status);
  charts.update(terminal?job.id:null,model.attempts,model.methods,
   attempt=>taskTokens(attempt,currentSnapshot?.runs?.[attempt.run_id]?.tokens));
  const billing=model.cost.display;
  const reference=referenceCostMoney(billing),hasStored=Boolean(billing?.money?.entries||model.cost.amount!=null);
  root.querySelector('[data-currency-controls="statistics-total"]').hidden=Boolean(billing?.tokenPlanCalls&&billing.tokenPlanCalls===billing.calls&&!reference&&!hasStored);
  set(q('cost-caption'),reference&&!hasStored?'累计费用估算':'已知累计费用');
  if(billing){
   const scope=active.has(job.status)?'实时':'调用记录';
   renderLabCostMetric(q('cost'),q('cost-detail'),billing,{scope,terminal});
   renderLabCostMetric(q('cost'),q('cost-note'),billing,{scope,terminal,compact:true});
  }else{
   amount(q('cost'),model.cost);delete q('cost-detail').dataset.costSources;delete q('cost-note').dataset.costSources;
   set(q('cost-detail'),model.cost.incomplete?String(model.cost.incomplete)+' 次执行费用不完整':'');
   set(q('cost-note'),model.cost.incomplete?String(model.cost.incomplete)+' 次执行费用记录不完整':
     model.cost.amount==null?'等待费用记录':'含续测前的执行');
  }
  set(q('elapsed'),statisticsDuration(model.elapsed));
  set(q('final-rate'),model.finalRate==null?'尚未满足最终统计条件。未运行、阻塞或缺少有效验收的任务仍保留在计划中。':`${percent(model.finalRate)}。以整个计划的执行次数为分母，与有效验收成功率的分母不同。`);
  set(q('protocol'),`${benchmark} · ${job.suite==='official-protocol'||job.official_benchmark?'官方协议':'平台目录测评'} · ${job.benchmark_equivalent===true?'已声明官方等价':'不声明官方基准等价'}。原生评分保留在运行证据中。`);
  drawMethods();drawMatrix();drawDetail();
 }
 function update(value){
  if(jobId!==value?.id){
   close(false);jobId=value?.id;page=0;scope.value='all';search.value='';status.value='all';
   matrix.open=false;matrixPage=0;matrixSearch.value='';matrix.querySelector('.statistics-matrix-wrap').scrollLeft=0;
   matrixBody.replaceChildren();
   for(const header of [...matrixHead.children].slice(1))header.remove();
  }
  job=value;root.hidden=!value||value.kind!=='evaluation';if(root.hidden)close(false);arrange();paint();
 }
 const definitions=q('definitions');definitions.addEventListener('click',()=>show('definitions'));q('close').addEventListener('click',()=>close());
 definitions.setAttribute('aria-haspopup','dialog');definitions.setAttribute('aria-controls',dialog.id);definitions.setAttribute('aria-expanded','false');
 dialog.addEventListener('cancel',event=>{event.preventDefault();close();});let backdropDown=false;
 dialog.addEventListener('pointerdown',event=>{backdropDown=event.target===dialog;});dialog.addEventListener('click',event=>{if(event.target===dialog&&backdropDown)close();backdropDown=false;});
 scope.addEventListener('change',()=>{page=0;drawMethods();});q('prev').addEventListener('click',()=>{page--;drawMethods();});q('next').addEventListener('click',()=>{page++;drawMethods();});
 matrix.addEventListener('toggle',drawMatrix);
 matrixSearch.addEventListener('input',()=>{matrixPage=0;drawMatrix();});
 q('matrix-prev').addEventListener('click',()=>{matrixPage--;drawMatrix();});q('matrix-next').addEventListener('click',()=>{matrixPage++;drawMatrix();});
 detailFilter.querySelector('button').addEventListener('click',()=>{detailTask=null;detailPage=0;drawDetail();search.focus?.({preventScroll:true});});
 const filter=()=>{detailPage=0;drawDetail();};search.addEventListener('input',filter);status.addEventListener('change',filter);q('detail-prev').addEventListener('click',()=>{detailPage--;drawDetail();});q('detail-next').addEventListener('click',()=>{detailPage++;drawDetail();});
 const onCosts=()=>paint(),onNavigate=()=>close(false),onTab=event=>{const button=event.target.closest?.('[id^="monitor-tab-"]');if(button&&button.id!=='monitor-tab-analysis')close(false);};
 doc.addEventListener('tieract:lab-costs',onCosts);doc.addEventListener('tieract:navigate',onNavigate);doc.addEventListener('click',onTab);win.addEventListener('popstate',onNavigate);
 return {root,update,arrange,destroy(){close(false);doc.removeEventListener('tieract:lab-costs',onCosts);doc.removeEventListener('tieract:navigate',onNavigate);doc.removeEventListener('click',onTab);win.removeEventListener('popstate',onNavigate);root.remove();}};
}
