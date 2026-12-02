import {createSectionTabs} from './section_tabs.js';
import {labCostsFor,renderAttemptCost,renderTaskCost} from './lab_costs.js';
import {createLabStatistics} from './lab_statistics.js';
import {parsePageRoute} from './page_navigation.js';
import {labJobFor,labResponseTimes} from './lab_job_state.js';
import {evidenceMessage} from './evidence_values.js';
import {createCurrentTaskAnalysis} from './lab_task_analysis.js';
import {createAcceptanceDetail} from './lab_acceptance.js';
import {liveEvalEvidenceFor} from './lab_live_evidence.js';
import {createLabPublicUpdates} from './lab_public_updates.js';
import {attemptSeedLabel} from './lab_repeat_labels.js';
import {taskTokens} from './lab_task_tokens.js';

const live=new Set(['running','loading','waiting_resource','cancelling','queued','submitting']);
const terminal=new Set(['completed','failed','timed_out','blocked','cancelled','interrupted']);
const names={running:'运行中',loading:'准备环境',waiting_resource:'等待仿真资源',cancelling:'停止中',queued:'等待中',submitting:'提交中',not_run:'待运行',completed:'已结束',failed:'运行失败',timed_out:'达到时限',blocked:'条件不足',cancelled:'已停止',interrupted:'已中断',unconfirmed:'结果待确认'};
const phases={thinking:'模型推理',model_request:'模型推理',inference:'模型推理',executing:'工具执行',tool_call:'工具执行',observing:'采集观察',verifying:'环境验收',loading:'准备环境',queued:'等待资源',running:'执行中',planning:'规划任务'};
const number=value=>typeof value==='number'&&Number.isFinite(value)?value:null;
const nonnegative=value=>number(value)!==null&&value>=0?value:null;
const elapsed=value=>number(value)===null?'—':value<60?`${value.toFixed(1)} 秒`:`${Math.floor(value/60)} 分 ${Math.floor(value%60)} 秒`;
export function monitorAttempt(item){
 const status=item.status==='failed'&&(item.limit_reached==='max_wall_time'||item.error==='单任务墙钟预算已耗尽。')?'timed_out':item.status||'not_run';
 const passed=status==='completed'&&item.evaluation_valid===true&&item.success===true;
 const missed=status==='completed'&&item.evaluation_valid===true&&item.success===false;
 const attention=missed||['failed','timed_out','blocked','cancelled','interrupted','unconfirmed'].includes(status);
 const label=passed?'已通过':missed?'未通过':status==='completed'&&item.evaluation_valid!==true?'已结束 · 未验收':names[status]||'状态待确认';
 return {status,label,passed,attention,active:live.has(status),done:terminal.has(status),pending:status==='not_run',tone:passed?'success':attention?'attention':live.has(status)?'active':'neutral'};
}
export function monitorStats(job){
 const rows=(Array.isArray(job.attempts)?job.attempts:[]).map((item,index)=>{
   const status=terminal.has(job.status)&&live.has(item.status)
     ? job.status==='cancelled'?'cancelled':'interrupted'
     : item.status;
   const state=monitorAttempt({...item,status}),text=job.attempt_outcomes?.[index];
   const outcome=!state.passed&&['completed','timed_out','cancelled'].includes(state.status)&&typeof text==='string'?text.trim():'';
   return {...item,index,...state,outcome};
 });
 return {rows,total:rows.length,done:rows.filter(item=>item.done).length,active:rows.filter(item=>item.active).length,passed:rows.filter(item=>item.passed).length,attention:rows.filter(item=>item.attention).length,pending:rows.filter(item=>item.pending).length};
}

export function createLabMonitor(host){
 const doc=host.ownerDocument,get=id=>doc.getElementById(id),el=(tag,text,className)=>{const node=doc.createElement(tag);if(text!=null)node.textContent=text;if(className)node.className=className;return node;};
 const root=el('section',null,'lab-monitor monitor-refined');root.id='lab-monitor';host.classList.add('lab-monitor-detail');const heading=host.querySelector(':scope>.lab-actions');if(heading)heading.after(root);else host.prepend(root);
 root.innerHTML='<section class="monitor-overview"><div class="monitor-head"><div><h3>测评总览</h3><p data-monitor="identity"></p></div><span class="monitor-badge" data-monitor="state"></span></div><div class="monitor-metrics"></div><div class="monitor-progress" role="progressbar" aria-label="任务处理进度" aria-valuemin="0"><span></span></div></section><div class="monitor-sections"></div>';
 const query=name=>root.querySelector(`[data-monitor=${name}]`),tabs=createSectionTabs(root.querySelector('.monitor-sections'),'monitor',[['progress','任务进度'],['analysis','统计与结果'],['evidence','运行证据']]);
 const progress=tabs.panels.get('progress');
 progress.innerHTML=`<section class="monitor-current-grid" aria-label="当前任务">
   <div class="monitor-current"><div class="monitor-current-heading"><span class="monitor-caption">当前任务</span><button type="button" data-monitor="locate">执行详情 <span aria-hidden="true">↗</span></button></div>
   <strong data-monitor="current-name"></strong><p data-monitor="current-method"></p><p data-monitor="current-state"></p><p data-monitor="wait" hidden></p></div><div class="monitor-live-slot"></div></section>
   <section class="monitor-task-list" aria-label="任务列表"><div class="monitor-list-heading"><h3>任务列表</h3><div class="monitor-list-heading-meta"><span data-monitor="method-context"></span><div data-currency-controls="monitor-task-list"></div></div></div>
   <div class="monitor-task-toolbar"><div class="monitor-filters" role="group" aria-label="任务状态筛选"></div><label class="monitor-search"><span>搜索任务</span><input type="search" placeholder="搜索任务、方法或种子" aria-label="搜索任务"></label></div>
   <div class="monitor-table-scroll"><table class="monitor-task-table"><thead><tr><th scope="col">任务</th><th scope="col">状态 / 阶段</th><th scope="col">耗时</th><th scope="col" class="monitor-token-heading" title="当前这次执行中已记录的模型输入与输出 Token">模型 Token</th><th scope="col" class="monitor-cost-heading" title="当前这次执行的模型费用">模型费用</th><th scope="col">详情</th></tr></thead><tbody></tbody></table></div>
   <div class="monitor-empty" hidden><strong>没有匹配的任务</strong><p>调整状态筛选或搜索词后再试。</p><button type="button" data-monitor="reset-filter">查看全部任务</button></div>
   <div class="monitor-pagination"><span></span><button type="button" data-page="prev" aria-label="上一页任务">上一页</button><button type="button" data-page="next" aria-label="下一页任务">下一页</button></div></section>`;
 const drawer=el('dialog',null,'monitor-inspector');drawer.id='monitor-task-detail';drawer.hidden=true;drawer.setAttribute('aria-labelledby','monitor-detail-title');
 drawer.innerHTML='<header class="monitor-inspector-heading"><div class="monitor-attempt-identity"><span class="monitor-caption">子任务详情</span><h4 id="monitor-detail-title" tabindex="-1" autofocus></h4><p class="monitor-inspector-note"></p></div><div class="monitor-inspector-actions"><details class="monitor-inspector-cost"><summary>费用</summary><div class="attempt-cost"></div></details><button type="button" class="secondary" data-monitor="result" hidden>结果与视频</button><button type="button" data-monitor="close-detail" aria-label="关闭子任务详情" title="关闭详情（Esc）">×</button></div></header><div class="monitor-inspector-body"><p class="monitor-inspector-reason" hidden></p><section class="monitor-acceptance-detail" aria-label="环境验收"></section><div class="monitor-timeline-slot"></div></div>';
 root.append(drawer);
 const statistics=createLabStatistics(tabs.panels.get('analysis'));
 const filterNames=[['all','全部'],['active','进行中'],['pending','待运行'],['done','已结束'],['attention','需关注']];
 const filters=root.querySelector('.monitor-filters'),tbody=root.querySelector('tbody'),search=root.querySelector('input[type=search]'),inspector=root.querySelector('.monitor-inspector');
 for(const [key,label] of filterNames){const button=el('button',label);button.type='button';button.dataset.filter=key;button.addEventListener('click',()=>{filter=key;page=0;drawRows();});filters.append(button);}
 let job=null,stats={rows:[]},jobId=null,filter='all',page=0,selected=null,selectedRun=null,current=null,returnFocus=null,returnScroll=[],returnAnchor=null;
 const currentElapsed=el('span'),win=doc.defaultView;
 currentElapsed.style.fontVariantNumeric='tabular-nums';
 currentElapsed.title='从子任务开始计时，包含环境准备及资源等待。';
 const currentAnalysis=createCurrentTaskAnalysis(doc);
 const liveSlot=root.querySelector('.monitor-live-slot');
 const publicActivity=createLabPublicUpdates(doc,(round,runId)=>{
   if(current?.run_id===runId)inspect(current.index,{scroll:false,round,runId});
 });
 liveSlot.append(publicActivity.root);
 root.querySelector('.monitor-current').append(currentAnalysis.root);
 let clocks=new Map(),clockTimer=null;
 function syncClocks(){
   const previous=clocks;clocks=new Map();
   if(job?.kind!=='evaluation'||!live.has(job.status)||job.status==='queued')return;
   const now=performance.now();
   const receipt=labResponseTimes.get(job);
   const serverTime=Math.max(receipt?.serverTime||0,Date.parse(job.updated_at)||0);
   const receiptAge=receipt?Math.max(0,now-receipt.receivedAt)/1000:0;
   for(const item of stats.rows){
     if(!item.active||['queued','submitting'].includes(item.status))continue;
     const start=Date.parse(item.started_at);
     const sample=nonnegative(item.elapsed_s);
     const sinceStart=Number.isFinite(start)&&serverTime>0?(serverTime-start)/1000:null;
     if(sinceStart===null&&sample===null)continue;
     const prior=previous.get(item.index);
     const same=prior&&prior.job===job.id&&prior.start===item.started_at&&
       (!prior.runId||!item.run_id||prior.runId===item.run_id);
     clocks.set(item.index,{job:job.id,start:item.started_at,runId:item.run_id,at:now,
       seconds:Math.max(Math.max(0,sample??0,sinceStart??0)+receiptAge,same?prior.seconds+(now-prior.at)/1000:0)});
   }
 }
 function durationText(item,now){
   const clock=clocks.get(item.index);
   if(!clock)return elapsed(item.elapsed_s);
   const seconds=Math.floor(clock.seconds+Math.max(0,now-clock.at)/1000);
   return seconds<60?`${seconds} 秒`:elapsed(seconds);
 }
 function paintElapsed(){
   if(progress.closest('[hidden]')||doc.hidden)return;
   const now=performance.now();
   currentAnalysis.tick(now);
   if(current){const text=durationText(current,now);if(currentElapsed.textContent!==text)currentElapsed.textContent=text;}
   for(const row of tbody.querySelectorAll('tr[data-current="true"]')){
     const item=stats.rows[Number(row.dataset.index)],cell=row.querySelector('.monitor-elapsed');
     if(item&&cell){const text=durationText(item,now);if(cell.textContent!==text)cell.textContent=text;}
   }
 }
 function stopClock(){if(clockTimer!==null)win.clearInterval(clockTimer);clockTimer=null;}
 function scheduleClock(){
   if((!clocks.size&&!currentAnalysis.wallTicking)||progress.closest('[hidden]')||doc.hidden){stopClock();return;}
   paintElapsed();
   if(clockTimer===null)clockTimer=win.setInterval(paintElapsed,1000);
 }
 doc.addEventListener('visibilitychange',scheduleClock);
 win.addEventListener('pagehide',stopClock);win.addEventListener('pageshow',scheduleClock);
 const visibilityObserver=new win.MutationObserver(scheduleClock);
 for(let parent=progress;parent;parent=parent.parentElement)visibilityObserver.observe(parent,{attributes:true,attributeFilter:['hidden']});
 function paintCurrentAnalysis(){
   const snapshot=current?liveEvalEvidenceFor(doc,jobId,current.index):null;
   const matching=snapshot?.runId===(current?.run_id??null)?snapshot:null;
   const now=performance.now();
   const plan=job?.frozen_plan?.spec??job?.spec;
   const native=current?.official_request;
   const context=current?{
     identity:JSON.stringify([jobId,current.index,current.started_at,current.run_id]),
     running:current.status==='running',
     recorded:nonnegative(current.budget_wall_s),
     controller:current.run_id&&!native?nonnegative(current.elapsed_s):null,
     limit:nonnegative(native?native.max_wall_time_s:plan?.max_wall_time_s),
     receivedAt:labResponseTimes.get(job)?.receivedAt??now,
   }:null;
   currentAnalysis.update(matching,now,Boolean(current),context);
   paintPublicActivity(matching);
 }
 function paintPublicActivity(snapshot){
   const frame=get('lab-live-panel')?.dataset,runId=current?.run_id;
   const matchingFrame=runId&&frame?.frameRun===runId?frame:null;
   publicActivity.update({
     key:current?JSON.stringify([jobId,current.index,current.started_at,runId]):null,
     active:Boolean(current),runId,round:current?.round,phase:current?.phase||current?.status,
     frameRound:matchingFrame?.frameRound!=null?Number(matchingFrame.frameRound):null,
     framePhase:matchingFrame?.framePhase,updates:snapshot?.publicUpdates,
   });
 }
 const onFrameRendered=()=>{
   if(!current)return;
   const snapshot=liveEvalEvidenceFor(doc,jobId,current.index);
   paintPublicActivity(snapshot?.runId===(current.run_id??null)?snapshot:null);
 };
 doc.addEventListener('tieract:lab-frame-rendered',onFrameRendered);
 const onLiveEvidence=event=>{
   const detail=event.detail;
   if(!current||detail?.jobId!==jobId||detail.index!==current.index||detail.previous!=null)return;
   if((detail.runId??null)!==(current.run_id??null))return;
   paintCurrentAnalysis();scheduleClock();
 };
 doc.addEventListener('tieract:lab-live-evidence',onLiveEvidence);
 const currentCost=el('div',null,'attempt-cost'),selectedCost=inspector.querySelector('.attempt-cost');
 root.querySelector('.monitor-current').append(currentCost);
 function paintCosts(){
   const snapshot=labCostsFor(doc);
   currentCost.hidden=!current;
   renderAttemptCost(currentCost,{jobId,attempt:current,snapshot});
   if(selected!==null)renderAttemptCost(selectedCost,{jobId,attempt:inspectedAttempt(),snapshot,label:'此子任务费用',controlKey:'inspected-attempt'});
 }
 const onCosts=()=>{
   if(!root.isConnected)return;
   paintCosts();
   const snapshot=taskUsageSnapshot();
   for(const row of tbody.children){
     const item=stats.rows[Number(row.dataset.index)];
     if(item)paintTaskUsage(row,item,snapshot);
   }
 };
 doc.addEventListener('tieract:lab-costs',onCosts);
 const reason=inspector.querySelector('.monitor-inspector-reason');
 const inspectionBody=inspector.querySelector('.monitor-inspector-body');
 const timelineSlot=inspector.querySelector('.monitor-timeline-slot');
 const acceptanceDetail=createAcceptanceDetail(inspector.querySelector('.monitor-acceptance-detail'));
 // Keep the execution itself first. The shared timeline still owns and updates
 // its Router statistics; wrap the original node without copying its data.
 function foldRouting(){
   for(const node of inspector.querySelectorAll('.router-trace-summary')){
     let fold=node.closest('.monitor-routing-detail');
     if(!fold){fold=el('details',null,'monitor-routing-detail');fold.append(el('summary','模型路由与用量'));node.parentElement.append(fold);fold.append(node);}
     const hidden=!node.textContent.trim();if(fold.hidden!==hidden)fold.hidden=hidden;
   }
 }
 const detailObserver=new doc.defaultView.MutationObserver(foldRouting);detailObserver.observe(inspector,{childList:true,subtree:true,characterData:true});
 const resultButton=query('result');
 resultButton.addEventListener('click',()=>{const item=inspectedAttempt();if(item?.run_id){dismiss({restoreFocus:false});doc.defaultView.dispatchEvent(new doc.defaultView.CustomEvent('embodiworks:open-result',{detail:{run_id:item.run_id}}));}});
 const pageSize=8;
 const method=item=>job.methods?.[item.method_id]?.recipe?.name||'历史方法';
 const task=item=>item.name||item.task_id||'未命名任务';
 const phase=item=>phases[item.phase]||(/[\u3400-\u9fff]/.test(item.phase||'')?item.phase:item.active?item.label:'—');
 function inspectedAttempt(){
   const item=stats.rows[selected];
   const past=item?.previous_attempts?.find(attempt=>attempt.run_id===selectedRun);
   return past?{...item,...past,active:false,label:'历史尝试',outcome:''}:item;
 }
 function inspectedPrevious(){
   if(!selectedRun)return null;
   const index=stats.rows[selected]?.previous_attempts?.findIndex(attempt=>attempt.run_id===selectedRun);
   return index>=0?index:null;
 }
 function paintAcceptance(item){
   const previous=inspectedPrevious();
   const runId=item.run_id??null;
   const key=JSON.stringify([jobId,selected,previous,runId,item.started_at]);
   const record=liveEvalEvidenceFor(doc,jobId,selected,previous);
   const evidence=record&&(record.runId??null)===runId?record:null;
   // New evidence can change the height above the execution timeline. If the
   // reader is already in that timeline, compensate only the actual shift.
   const top=timelineSlot.getBoundingClientRect().top;
   const readingTimeline=inspectionBody.scrollTop>0&&top<=inspectionBody.getBoundingClientRect().top;
   acceptanceDetail.update({key,evidence,active:item.active,runId});
   if(readingTimeline){
     const shift=timelineSlot.getBoundingClientRect().top-top;
     if(shift)inspectionBody.scrollTop+=shift;
   }
   return key;
 }
 let inspectionKey=null;
 const onAcceptanceEvidence=event=>{
   if(selected===null||inspector.hidden)return;
   const {jobId:requested,index,previous,runId}=event.detail||{};
   const item=inspectedAttempt();
   if(item&&requested===jobId&&index===selected&&(previous??null)===inspectedPrevious()&&(runId??null)===(item.run_id??null))paintAcceptance(item);
 };
 doc.addEventListener('tieract:lab-live-evidence',onAcceptanceEvidence);
 function inspect(index,{scroll=true,round,runId,poll=false}={}){
   const current=stats.rows[index];if(!current)return;
   if(runId&&runId!==current.run_id&&!current.previous_attempts?.some(attempt=>attempt.run_id===runId))return;
   selected=index;selectedRun=runId||null;
   const item=inspectedAttempt(),opening=inspector.hidden;inspector.hidden=false;
   if(opening){
     returnFocus=doc.activeElement;returnScroll=[];
     for(let node=host;node;node=node.parentElement)if(node.scrollTop||node.scrollLeft)returnScroll.push([node,node.scrollTop,node.scrollLeft]);
     const anchor=returnFocus?.closest?.('tr')||query('current-name'),scroller=host.closest('main');
     returnAnchor=anchor?.getBoundingClientRect&&scroller?{node:anchor,scroller,top:anchor.getBoundingClientRect().top}:null;
     if(typeof inspector.showModal==='function')inspector.showModal();else inspector.setAttribute('open','');
     inspectionBody.scrollTop=0;
   }
   inspector.querySelector('h4').textContent=task(item);
   inspector.querySelector('.monitor-inspector-note').textContent=`${method(item)} · ${attemptSeedLabel(item)} · ${item.label}`;
   paintCosts();
   const explanation=item.outcome||(item.status!=='timed_out'&&item.error?evidenceMessage(item.error):'');
   if(reason.textContent!==explanation)reason.textContent=explanation;
   reason.dataset.outcome=String(Boolean(item.outcome));reason.hidden=!explanation;resultButton.hidden=!item.run_id;
   inspector.querySelector('.monitor-inspector-cost').hidden=!item.run_id;
   for(const button of tbody.querySelectorAll('[data-inspect]')){const active=Number(button.dataset.inspect)===index;button.setAttribute('aria-expanded',String(active));button.closest('tr').dataset.selected=String(active);}
   // Opening a detail must not move the underlying list. Polling only refreshes
   // its contents; never reopen, refocus or scroll an already-open drawer.
   const previousKey=inspectionKey;
   inspectionKey=paintAcceptance(item);
   if(opening){inspector.querySelector('h4').focus?.({preventScroll:true});restoreScroll(returnScroll,returnAnchor);}
   if(!poll||inspectionKey!==previousKey)doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:inspect-attempt',{detail:{index,scroll:false,round,runId}}));
 }
 function restoreScroll(positions,anchor){
   for(const [node,top,left] of positions)if(node.isConnected){node.scrollTop=top;node.scrollLeft=left;}
   // Live status/cost updates can change content height above the list. Keep
   // the user's visible row in place, not only an obsolete scroll offset.
   if(anchor?.node.isConnected&&anchor.scroller.isConnected)anchor.scroller.scrollTop+=anchor.node.getBoundingClientRect().top-anchor.top;
 }
 function dismiss({restoreFocus=true,navigate=false}={}){
   const wasOpen=!inspector.hidden,positions=returnScroll,anchor=returnAnchor;inspector.hidden=true;selected=null;selectedRun=null;inspectionKey=null;returnScroll=[];returnAnchor=null;
   if(inspector.hasAttribute('open')){if(typeof inspector.close==='function')inspector.close();else inspector.removeAttribute('open');}
   if(wasOpen){
     inspector.querySelector('.monitor-inspector-cost').open=false;
     doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:close-attempt'));
   }
   for(const button of tbody.querySelectorAll('[data-inspect]')){button.setAttribute('aria-expanded','false');button.closest('tr').dataset.selected='false';}
   if(wasOpen&&restoreFocus&&returnFocus?.isConnected)returnFocus.focus?.({preventScroll:true});returnFocus=null;
   if(wasOpen&&navigate)doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:navigate',{detail:{path:'lab/job/'+encodeURIComponent(jobId)+'/'+(tabs.panels.get('evidence').hidden?'progress':'evidence')}}));
   if(wasOpen&&restoreFocus){restoreScroll(positions,anchor);const id=jobId,path=doc.defaultView.location?.hash;doc.defaultView.requestAnimationFrame?.(()=>{if(root.isConnected&&jobId===id&&inspector.hidden&&doc.defaultView.location?.hash===path)restoreScroll(positions,anchor);});}
 }
 inspector.addEventListener('cancel',event=>{event.preventDefault();dismiss({navigate:true});});
 // A click starting inside the drawer and ending outside must not close it.
 let backdropDown=false;
 inspector.addEventListener('pointerdown',event=>{backdropDown=event.target===inspector;});
 inspector.addEventListener('click',event=>{if(event.target===inspector&&backdropDown)dismiss({navigate:true});backdropDown=false;});
 for(const [key,button] of tabs.buttons)button.addEventListener('click',()=>{if(key!=='progress')dismiss({restoreFocus:false});});
 function taskUsageSnapshot(){
   const snapshot=labCostsFor(doc);
   return snapshot?.jobId===jobId?snapshot:null;
 }
 function paintTaskUsage(row,item,snapshot){
   const entry=item.run_id?snapshot?.runs?.[item.run_id]:null;
   renderTaskCost(row.querySelector('.monitor-cost'),item,entry);
   const {value,partial}=taskTokens(item,entry?.tokens);
   const cell=row.querySelector('.monitor-tokens');
   const amount=cell.querySelector('.monitor-token-value'),note=cell.querySelector('.monitor-token-partial');
   let state='measured',label,description;
   if(value!==null){
     label=value.toLocaleString('zh-CN');
     if(partial)state='partial';
     description=partial?'仅统计此子任务当前执行中已记录的 Token，合计可能更高。':'此子任务当前执行的模型输入与输出 Token 合计。';
     if(entry?.error)description+='调用记录暂未刷新，显示已有用量。';
   }else if(item.pending||item.status==='blocked'&&!item.run_id){
     state='pending';label='—';description='此子任务尚未调用模型。';
   }else if(entry?.error){
     state='unavailable';label='暂不可用';description='调用记录暂时无法读取。';
   }else if(item.active){
     state='waiting';label='待返回';description='等待本次执行返回模型用量。';
   }else if(item.done&&item.run_id&&!entry?.tokens){
     state='loading';label='读取中';description='正在读取此子任务的调用记录。';
   }else{
     state='unavailable';label='未记录';description='此子任务没有可用的模型 Token 记录。';
   }
   if(amount.textContent!==label)amount.textContent=label;
   const hideNote=state!=='partial';
   if(note.hidden!==hideNote)note.hidden=hideNote;
   if(cell.dataset.tokenState!==state)cell.dataset.tokenState=state;
   if(cell.title!==description)cell.title=description;
 }
 function drawRows(){
   const query=search.value.trim().toLowerCase();
   const matching=stats.rows.filter(item=>(filter==='all'||item[filter])&&(!query||`${task(item)} ${method(item)} ${attemptSeedLabel(item)}`.toLowerCase().includes(query)));
   page=Math.min(page,Math.max(0,Math.ceil(matching.length/pageSize)-1));
   for(const button of filters.children){const key=button.dataset.filter,count=key==='all'?stats.total:stats[key];const text=`${filterNames.find(([name])=>name===key)[1]} ${count??0}`;if(button.textContent!==text)button.textContent=text;button.setAttribute('aria-pressed',String(filter===key));}
   const visible=matching.slice(page*pageSize,(page+1)*pageSize),before=new Map([...tbody.children].map(node=>[Number(node.dataset.index),node])),multipleMethods=new Set(stats.rows.map(item=>item.method_id)).size>1;
   const usageSnapshot=taskUsageSnapshot();
   for(const item of visible){
     let row=before.get(item.index);before.delete(item.index);
     if(!row){row=el('tr');row.dataset.index=String(item.index);row.innerHTML='<td><div class="monitor-task-title"><span class="monitor-task-number"></span><strong></strong></div><div class="monitor-task-meta"><span class="monitor-seed"></span><small></small></div></td><td><span class="monitor-badge"></span><span class="monitor-phase"></span><p class="monitor-outcome" hidden></p></td><td class="monitor-elapsed"></td><td class="monitor-tokens"><span class="monitor-token-label">Token</span><span class="monitor-token-value"></span><small class="monitor-token-partial" hidden>部分</small></td><td class="monitor-cost"><span class="monitor-cost-label">费用</span><span class="monitor-cost-value"></span><small class="monitor-cost-note" hidden></small><small class="monitor-cost-reference" hidden>另有参考 <span class="monitor-reference-value"></span></small></td><td><button type="button" aria-haspopup="dialog" aria-controls="monitor-task-detail">查看 <span aria-hidden="true">↗</span></button></td>';const button=row.querySelector('button');button.dataset.inspect=String(item.index);button.addEventListener('click',()=>inspect(Number(row.dataset.index)));}
     const outcome=row.querySelector('.monitor-outcome');
     if(outcome.textContent!==item.outcome)outcome.textContent=item.outcome;
     outcome.hidden=!item.outcome;
     const values=[[row.querySelector('strong'),task(item)],[row.querySelector('.monitor-task-number'),String(item.index+1).padStart(2,'0')],[row.querySelector('.monitor-seed'),attemptSeedLabel(item)],[row.querySelector('small'),multipleMethods?method(item):''],[row.querySelector('.monitor-badge'),item.label],[row.querySelector('.monitor-phase'),item.active?phase(item):''],[row.querySelector('.monitor-elapsed'),durationText(item,performance.now())]];
     for(const [node,text] of values)if(node.textContent!==text)node.textContent=text;
     paintTaskUsage(row,item,usageSnapshot);
     row.querySelector('small').hidden=!multipleMethods;row.querySelector('small').title=method(item);row.querySelector('strong').title=task(item);row.querySelector('button').setAttribute('aria-label',`查看 ${task(item)}，${attemptSeedLabel(item)} 的执行详情`);
     row.querySelector('.monitor-badge').dataset.tone=item.tone;row.querySelector('.monitor-badge').dataset.state=item.status;row.dataset.current=String(item.active);row.querySelector('button').setAttribute('aria-expanded',String(item.index===selected&&!inspector.hidden));
     row.dataset.selected=String(item.index===selected&&!inspector.hidden);
     // Reuse nodes and order: polling must not reset keyboard focus or scroll.
     if(tbody.children[visible.indexOf(item)]!==row)tbody.insertBefore(row,tbody.children[visible.indexOf(item)]||null);
   }
   for(const row of before.values())row.remove();
   root.querySelector('.monitor-empty').hidden=matching.length>0;
   root.querySelector('.monitor-pagination>span').textContent=matching.length?`${page*pageSize+1}–${Math.min((page+1)*pageSize,matching.length)} 项，共 ${matching.length} 项`:'0 项';
   root.querySelector('[data-page=prev]').disabled=page===0;root.querySelector('[data-page=next]').disabled=(page+1)*pageSize>=matching.length;
 }
 search.addEventListener('input',()=>{page=0;drawRows();});
 query('reset-filter').addEventListener('click',()=>{search.value='';filter='all';page=0;drawRows();search.focus?.({preventScroll:true});});
 root.querySelector('[data-page=prev]').addEventListener('click',()=>{page--;drawRows();});root.querySelector('[data-page=next]').addEventListener('click',()=>{page++;drawRows();});
 query('locate').addEventListener('click',()=>{if(!current)return;filter='all';search.value='';page=Math.floor(current.index/pageSize);tabs.set('progress');drawRows();inspect(current.index);});
 query('close-detail').addEventListener('click',()=>dismiss({navigate:true}));
 const onOpenAttempt=event=>{if(event.detail?.jobId===jobId)inspect(event.detail.index,{scroll:false});};
 doc.addEventListener('tieract:open-attempt',onOpenAttempt);
 const onNavigate=event=>{if(event.detail?.path&&!event.detail.path.endsWith('/attempt/'+selected))dismiss({restoreFocus:false});};
 doc.addEventListener('tieract:navigate',onNavigate);
 const onHistory=()=>{if(!doc.defaultView.location?.hash?.endsWith('/job/'+jobId+'/attempt/'+selected))dismiss({restoreFocus:false});};doc.defaultView.addEventListener('popstate',onHistory);doc.defaultView.addEventListener('hashchange',onHistory);
  const onEvidenceTimeline=event=>{
   const {jobId:requested,index,round,runId}=event.detail||{};
   if(requested!==jobId||!Number.isInteger(index)||!stats.rows[index])return;
    if(tabs.panels.get('evidence').hidden){
      tabs.set('progress');filter='all';search.value='';page=Math.floor(index/pageSize);drawRows();
    }
   inspect(index,{round,runId});
  };
  doc.addEventListener('tieract:evidence-timeline',onEvidenceTimeline);
 const move=(target,ids)=>{for(const id of ids){const node=get(id);if(node&&!target.contains(node))target.append(node);}};
 function arrange(){
   move(liveSlot,['lab-live-panel']);
   const livePanel=get('lab-live-panel');
   if(livePanel?.parentElement===liveSlot&&livePanel.nextElementSibling!==publicActivity.root)livePanel.after(publicActivity.root);
   move(root.querySelector('.monitor-timeline-slot'),['lab-execution-timeline']);
   const resumeNote=get('lab-resume-note'),taskList=root.querySelector('.monitor-task-list');
   if(resumeNote&&resumeNote.parentElement!==progress)taskList.before(resumeNote);
   move(tabs.panels.get('analysis'),['lab-job-summary','lab-benchmark-chart','lab-call-chart']);
   move(tabs.panels.get('evidence'),['lab-job-progress','lab-results']);
   const exportPanel=get('lab-export-evidence')?.closest('details');
   if(exportPanel&&!tabs.panels.get('evidence').contains(exportPanel))tabs.panels.get('evidence').append(exportPanel);
   statistics.arrange();
 }
 function update(value){
   if(!value?.id){stopClock();clocks.clear();current=null;paintCurrentAnalysis();dismiss({restoreFocus:false});statistics.update(null);root.hidden=true;return;}job=value;stats=monitorStats(job);root.hidden=false;
   syncClocks();
   statistics.update(value);
   const evaluation=job.kind==='evaluation'&&stats.total>0;
   if(jobId!==job.id){
     dismiss({restoreFocus:false});jobId=job.id;filter='all';page=0;search.value='';
     const route=parsePageRoute(doc.defaultView.location?.hash);
     const addressed=route.page==='lab'&&route.kind==='job'&&route.id===job.id;
     const section=addressed?route.section:evaluation?'progress':'analysis';
     tabs.set(section==='progress'&&!evaluation?'analysis':section);
   }
   root.querySelector('.monitor-overview').hidden=!evaluation;tabs.buttons.get('progress').hidden=!evaluation;
   arrange();if(!evaluation){stopClock();current=null;paintCurrentAnalysis();return;}
   current=live.has(job.status)?stats.rows.find(item=>item.active)||null:null;
   paintCurrentAnalysis();
   query('identity').textContent=`${stats.total} 次任务 · ${new Set(stats.rows.map(item=>item.method_id)).size} 种方法`;
   query('state').textContent=names[job.status]||'状态待确认';query('state').dataset.tone=live.has(job.status)?'active':['failed','blocked','interrupted'].includes(job.status)?'attention':'neutral';
   query('state').dataset.state=job.status;root.querySelector('.monitor-overview').dataset.state=job.status;
   const metrics=root.querySelector('.monitor-metrics'),pairs=[['已处理',`${stats.done} / ${stats.total}`],['已通过',stats.passed],['需关注',stats.attention],['待运行',stats.pending]];
   if(!metrics.children.length)for(const [label] of pairs){const cell=el('div');cell.append(el('span',label),el('strong',''));metrics.append(cell);}
   pairs.forEach(([,value],index)=>{const node=metrics.children[index].querySelector('strong');if(node.textContent!==String(value))node.textContent=String(value);});
   const bar=root.querySelector('.monitor-progress');bar.setAttribute('aria-valuemax',String(stats.total));bar.setAttribute('aria-valuenow',String(stats.done));bar.firstElementChild.style.width=`${stats.total?stats.done/stats.total*100:0}%`;
   query('current-name').textContent=current?task(current):live.has(job.status)?'等待下一项任务':stats.done===stats.total?'本次测评已结束':'本次测评已停止';
   query('current-method').textContent=current?`${method(current)} · ${attemptSeedLabel(current)}`:'';query('current-method').title=query('current-method').textContent;query('current-method').hidden=!current;
   query('current-state').textContent=current?`${phase(current)}${number(current.round)!==null?` · 第 ${current.round} 轮`:''} · 已用 `:stats.pending?`尚有 ${stats.pending} 项未运行`:'在下方查看任务结果与执行记录。';
   if(current){currentElapsed.textContent=durationText(current,performance.now());query('current-state').append(currentElapsed);}
   query('locate').disabled=!current;query('locate').hidden=!current;root.querySelector('.monitor-current-grid').dataset.active=String(!!current);root.querySelector('.monitor-current-grid').dataset.state=current?.status||job.status;
   const methods=[...new Map(stats.rows.map(item=>[item.method_id,method(item)])).values()];query('method-context').textContent=methods.length===1?methods[0]:`${methods.length} 种方法`;query('method-context').title=methods.join('、');
   const resource=current?.resource_wait;
   const wait=resource?.status==='waiting'?`${resource.reason||'等待可用仿真资源。'}${Number.isInteger(resource.position)&&resource.position>0?` · 队列第 ${resource.position} 位`:''}`:get('lab-job-progress')?.querySelector('.lab-progress-wait')?.textContent||'';query('wait').textContent=wait;query('wait').hidden=!wait;
   drawRows();if(selected!==null&&!inspector.hidden){if(stats.rows[selected])inspect(selected,{scroll:false,runId:selectedRun,poll:true});else dismiss({restoreFocus:false});}
   paintCosts();scheduleClock();
 }
 return {root,update,arrange,tabs,destroy(){stopClock();clocks.clear();doc.removeEventListener('visibilitychange',scheduleClock);win.removeEventListener('pagehide',stopClock);win.removeEventListener('pageshow',scheduleClock);visibilityObserver.disconnect();statistics.destroy();detailObserver.disconnect();publicActivity.destroy();dismiss({restoreFocus:false});doc.removeEventListener('tieract:evidence-timeline',onEvidenceTimeline);doc.removeEventListener('tieract:lab-costs',onCosts);doc.removeEventListener('tieract:lab-live-evidence',onAcceptanceEvidence);doc.removeEventListener('tieract:lab-live-evidence',onLiveEvidence);doc.removeEventListener('tieract:lab-frame-rendered',onFrameRendered);doc.removeEventListener('tieract:open-attempt',onOpenAttempt);doc.removeEventListener('tieract:navigate',onNavigate);doc.defaultView.removeEventListener('popstate',onHistory);doc.defaultView.removeEventListener('hashchange',onHistory);root.remove();}};
}

export function installLabMonitor(doc=document){
 let summary=null,view=null,last;
 function refresh(){
   const next=doc.getElementById('lab-job-summary');
   if(!next){if(view){view.destroy();view=null;summary=null;last=undefined;}return;}
   if(next!==summary){view?.destroy();summary=next;view=createLabMonitor(summary.parentElement);last=undefined;}
   const value=labJobFor(doc);if(value===last)return;
   last=value;view.update(value);
   if(value)doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:lab-job-rendered',{detail:{id:value.id}}));
 }
 const observer=new doc.defaultView.MutationObserver(refresh);observer.observe(doc.body,{childList:true,subtree:true});
 doc.addEventListener('tieract:lab-job-state',refresh);
 refresh();
 return ()=>{observer.disconnect();doc.removeEventListener('tieract:lab-job-state',refresh);view?.destroy();};
}
