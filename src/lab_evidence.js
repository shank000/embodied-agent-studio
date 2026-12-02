import {actorStore,actorBadge,actorDetail} from './lab_actor_evidence.js';
import {evidenceMarkup,evidenceMessage,updateEvidencePages} from './evidence_values.js';
import {attemptRepeatLabel,attemptSeedLabel} from './lab_repeat_labels.js';
const evidenceLive=new Set(['queued','loading','running','waiting_resource','cancelling','submitting','unconfirmed']);
const evidenceEnded=new Set(['completed','failed','timed_out','blocked','cancelled','interrupted']);
const phaseNames={thinking:'模型推理',model_request:'模型推理',inference:'模型推理',executing:'工具执行',tool_call:'工具调用',observing:'采集观察',verifying:'环境验收',loading:'准备环境',queued:'等待资源',running:'执行中',planning:'任务规划'};
const statuses=[['all','全部状态'],['active','进行中'],['passed','已通过'],['missed','未通过'],['timed_out','达到时限'],['failed','运行异常'],['blocked','条件不足'],['stopped','已停止'],['not_run','未运行'],['unverified','未验收']];
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const duration=value=>!finite(value)?'—':value<60?`${value.toFixed(1)} 秒`:value<3600?`${Math.floor(value/60)} 分 ${Math.floor(value%60)} 秒`:`${Math.floor(value/3600)} 小时 ${Math.floor(value%3600/60)} 分`;
const taskName=row=>row.name||String(row.task_id||row.key?.split('/').at(-1)||'未命名任务').replaceAll('_',' ');
const methodName=(job,id)=>job.methods?.[id]?.recipe?.name||'历史方法';
const sameTask=(item,task)=>item.method_id===task.method_id&&(task.key?item.key===task.key:!!task.task_id&&item.task_id===task.task_id);
export function evidenceStatus(item){
 const status=item.status==='failed'&&(item.limit_reached==='max_wall_time'||item.error==='单任务墙钟预算已耗尽。')?'timed_out':item.status||'not_run';
 const key=status==='completed'?item.evaluation_valid===true?(item.success===true?'passed':item.success===false?'missed':'unverified'):'unverified':evidenceLive.has(status)?'active':['cancelled','interrupted'].includes(status)?'stopped':status;
 return {key,status,label:({passed:'已通过',missed:'未通过',active:'进行中',timed_out:'达到时限',failed:'运行异常',blocked:'条件不足',stopped:'已停止',not_run:'未运行',unverified:'未验收'})[key]||'状态待确认',tone:key==='passed'?'success':key==='active'?'active':['failed','missed','blocked','timed_out'].includes(key)?'attention':'neutral'};
}
export function evidenceRows(job,view,{query='',method='',status='all',task=null}={}){
 const text=query.trim().toLocaleLowerCase();
 return (job?.[view==='tasks'?'tasks':'attempts']||[]).map((item,index)=>({item,index})).filter(({item})=>
  (!method||item.method_id===method)&&(!task||sameTask(item,task))&&
  (view==='tasks'||status==='all'||evidenceStatus(item).key===status)&&
  (!text||[taskName(item),item.task_id,item.key,methodName(job,item.method_id),item.seed,attemptRepeatLabel(item)].join(' ').toLocaleLowerCase().includes(text)));
}

export function createLabEvidenceView(host,{onRetest=()=>{},onTimeline=()=>{},onResult=()=>{},loadActorEvidence}={}){
 const doc=host.ownerDocument,el=(tag,text,cls)=>{const n=doc.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
 const set=(node,text)=>{const value=String(text??'—');if(node.textContent!==value)node.textContent=value;};
 host.classList.add('lab-evidence-view');host.hidden=true;
 host.innerHTML='<div class="evidence-head"><div><h3>运行证据</h3><p>按任务汇总，按每次执行追溯。</p></div><span class="evidence-total"></span></div><div class="evidence-tabs" role="tablist" aria-label="证据视图"><button type="button" id="evidence-tab-tasks" role="tab" data-evidence-view="tasks">任务汇总</button><button type="button" id="evidence-tab-attempts" role="tab" data-evidence-view="attempts">逐次执行</button></div><div class="evidence-toolbar"><input type="search" aria-label="搜索运行证据" placeholder="搜索任务、方法或种子"><select aria-label="筛选证据方法"></select><select aria-label="筛选执行状态"></select></div><div class="evidence-scope" hidden><span></span><button type="button">清除任务筛选</button></div><p class="evidence-note"></p><section class="evidence-content" role="tabpanel" id="evidence-content"><div class="evidence-table-wrap"><table class="evidence-table"><thead></thead><tbody></tbody></table></div><div class="evidence-empty" hidden>没有匹配的记录，请调整筛选条件。</div><div class="evidence-pagination"><span></span><button type="button" data-evidence-page="prev" aria-label="上一页证据">上一页</button><output></output><button type="button" data-evidence-page="next" aria-label="下一页证据">下一页</button></div></section><details class="evidence-native" hidden><summary>原生评测指标</summary><section data-native-batches><h4>回合统计</h4><div></div></section><section data-native-scores><h4>得分统计</h4><div></div></section></details>';
 const q=s=>host.querySelector(s),tabs=[...host.querySelectorAll('[data-evidence-view]')],search=q('input'),[methodSelect,statusSelect]=host.querySelectorAll('select'),thead=q('thead'),tbody=q('tbody'),scope=q('.evidence-scope'),native=q('.evidence-native');
 const controls=el('div',null,'evidence-controls');q('.evidence-head').after(controls);controls.append(q('.evidence-tabs'),q('.evidence-toolbar'));
 let job=null,jobId=null,view='tasks',page=0,selected=null,task=null,methodSignature='',headerView='',extraSignature='';
 const pageSize=8,caches={tasks:new Map(),attempts:new Map()};
 const detailRow=el('tr',null,'evidence-detail-row'),detailCell=el('td');detailCell.colSpan=6;detailRow.append(detailCell);
 detailCell.innerHTML='<div class="evidence-detail"><div class="evidence-detail-head"><strong></strong><button type="button" data-evidence-close>收起详情</button></div><dl class="evidence-facts"></dl><p class="evidence-reason" hidden></p><div class="evidence-detail-actions"><button type="button" data-evidence-timeline>执行时间线</button><button type="button" data-evidence-result>结果与视频</button></div><div class="evidence-extra"></div></div>';
 const d=s=>detailCell.querySelector(s),facts=d('.evidence-facts');
 for(const label of ['执行状态','最终阶段','交互轮次','模型调用']){const pair=el('div');pair.append(el('dt',label),el('dd',''));facts.append(pair);}
 const retestAttempt=el('button','重测此执行','secondary lab-retest');retestAttempt.type='button';
 d('.evidence-detail-actions').append(retestAttempt);
 const canRetestAttempt=item=>!job?.retest_origin_job_id&&(job?.features?.retest_merge===true||job?.features?.task_repeats===true||Number.isInteger(item?.repeat_index))&&
  !!item?.method_id&&!!item.key&&Number.isInteger(item.seed)&&item.supported!==false;
 const actor=actorStore(host,draw,loadActorEvidence);
 const piPanel=el('section',null,'pi-details');d('.evidence-detail-actions').before(piPanel);
 let visibleAttempts=[];
 function watchActor() {
  const selectedAttempt=view==='attempts'?job?.attempts?.[selected]:null;
  const past=[...detailCell.querySelectorAll('details[data-kind=previous][open] [data-past-pi]')]
    .map(panel=>selectedAttempt?.previous_attempts?.[Number(panel.dataset.pastPi)]).filter(Boolean);
  actor.watch([...visibleAttempts,...past]);
 }
 const visibleObserver=doc.defaultView.MutationObserver?new doc.defaultView.MutationObserver(actor.wake):null;
 for(let n=host;n;n=n.parentElement)visibleObserver?.observe(n,{attributes:true,attributeFilter:['hidden']});
 // The monitor moves this panel to its tab after construction.
 doc.addEventListener('click',actor.wake);doc.addEventListener('visibilitychange',actor.wake);
 const closeDetail=()=>{selected=null;extraSignature='';draw();};d('[data-evidence-close]').addEventListener('click',closeDetail);
 d('[data-evidence-timeline]').addEventListener('click',()=>{if(job?.attempts?.[selected]?.run_id)onTimeline(selected,job.id);});
 d('[data-evidence-result]').addEventListener('click',()=>{const id=job?.attempts?.[selected]?.run_id;if(id)onResult(id);});
 retestAttempt.addEventListener('click',()=>{
  const item=job?.attempts?.[selected];
  if(canRetestAttempt(item)&&!evidenceLive.has(job.status))onRetest(job,item,{sourceAttemptIndex:selected});
 });
 function methodOptions(){
  const ids=[...new Set([...(job.tasks||[]),...(job.attempts||[])].map(item=>item.method_id).filter(Boolean))];
  const signature=JSON.stringify(ids.map(id=>[id,methodName(job,id)]));if(signature===methodSignature)return;
  methodSignature=signature;const value=methodSelect.value;methodSelect.replaceChildren();
  for(const [id,label] of [['','全部方法'],...ids.map(id=>[id,methodName(job,id)])]){const opt=el('option',label);opt.value=id;methodSelect.append(opt);}
  methodSelect.value=ids.includes(value)?value:'';methodSelect.hidden=ids.length<=1;
 }
 for(const [value,label] of statuses){const opt=el('option',label);opt.value=value;statusSelect.append(opt);}
 function tab(next){if(view===next)return;view=next;page=0;draw();}
 tabs.forEach((button,index)=>{
  button.setAttribute('aria-controls','evidence-content');button.addEventListener('click',()=>tab(button.dataset.evidenceView));
  button.addEventListener('keydown',event=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?1:1-index;tab(tabs[next].dataset.evidenceView);tabs[next].focus();}});
 });
 const filter=()=>{page=0;selected=null;draw();};search.addEventListener('input',filter);methodSelect.addEventListener('change',filter);statusSelect.addEventListener('change',filter);
 scope.querySelector('button').addEventListener('click',()=>{task=null;page=0;selected=null;draw();});
 q('[data-evidence-page=prev]').addEventListener('click',()=>{page=Math.max(0,page-1);selected=null;draw();});
 q('[data-evidence-page=next]').addEventListener('click',()=>{page++;selected=null;draw();});
 function taskExecutions(item){
  view='attempts';task={method_id:item.method_id,key:item.key,task_id:item.task_id,name:taskName(item)};search.value='';methodSelect.value='';statusSelect.value='all';page=0;
  selected=(job.attempts||[]).findIndex(a=>sameTask(a,item));if(selected<0)selected=null;
  draw();
 }
 function rowNode(index){
  let row=caches[view].get(index);if(row)return row;
  row=el('tr');row.dataset.evidenceIndex=String(index);row.dataset.evidenceKind=view;
  for(let i=0;i<5;i++)row.append(el('td'));
  row.children[0].append(el('strong',null,'evidence-task-name'),el('small',null,'evidence-method-name'));
  if(view==='tasks'){
   row.children[1].innerHTML='<span></span><div class="evidence-mini-track"><i></i></div>';
   const inspect=el('button','查看执行'),retest=el('button','重测','secondary lab-retest');inspect.type=retest.type='button';inspect.dataset.evidenceExecutions=String(index);retest.dataset.evidenceRetest=String(index);
   inspect.addEventListener('click',()=>taskExecutions(job.tasks[index]));retest.addEventListener('click',()=>{if(!job.retest_origin_job_id&&!evidenceLive.has(job.status))onRetest(job,job.tasks[index]);});row.children[4].append(inspect,retest);
  }else{
   row.children[2].append(el('span',null,'monitor-badge'));
   const open=el('button','查看详情');open.type='button';open.dataset.evidenceDetail=String(index);
   open.addEventListener('click',()=>{selected=selected===index?null:index;extraSignature='';draw();});row.children[4].append(open);
  }
  const cell=el('td',null,'pi-column'),button=el('button',null,'pi-inspect');button.type='button';cell.append(button);
  row.insertBefore(cell,row.lastElementChild);
  for(const [index,heading] of [...thead.querySelectorAll('th')].entries())row.children[index].dataset.label=heading.textContent;
  button.addEventListener('click',()=>{if(row.dataset.evidenceKind==='tasks')taskExecutions(job.tasks[index]);else{selected=index;draw();}});
  caches[view].set(index,row);return row;
 }
 function updateRow(row,item,index){
  set(row.querySelector('strong'),taskName(item));set(row.querySelector('small'),methodName(job,item.method_id));
  row.querySelector('small').title=methodName(job,item.method_id);
  const items=view==='tasks'?(job.attempts||[]).filter(a=>sameTask(a,item)):[item];
  const repeat=attemptRepeatLabel(item);
  const buttonPi=row.querySelector('.pi-inspect'),piKey=JSON.stringify(items.map(a=>{const v=actor.get(a);return [v.state,v.acknowledged,v.partial];}));
  if(buttonPi.dataset.key!==piKey){
   buttonPi.dataset.key=piKey;buttonPi.replaceChildren(actorBadge(doc,items,actor));
   buttonPi.setAttribute('aria-label',[taskName(item),repeat?attemptSeedLabel(item):null,'π0.5 '+buttonPi.textContent].filter(Boolean).join(' · '));
  }
  if(view==='tasks'){
   set(row.children[1].querySelector('span'),`${item.executed??'—'} / ${item.planned??'—'}`);
   row.querySelector('i').style.width=`${item.planned?Math.min(100,(item.executed||0)/item.planned*100):0}%`;
   set(row.children[2],`${item.successes??'—'} / ${item.valid_evaluations??'—'}`);
   set(row.children[3],item.unfinished?'待完成':finite(item.final_success_rate)?`${(item.final_success_rate*100).toFixed(1)}%`:'—');
   row.children[3].title='通过次数 ÷ 计划次数；未结束时暂不计算';
   const retest=row.querySelector('[data-evidence-retest]');retest.disabled=Boolean(job.retest_origin_job_id)||evidenceLive.has(job.status);retest.title=job.retest_origin_job_id?'从原测评发起重测':retest.disabled?'本次测评结束后可重测此任务':job.features?.retest_merge===true?'沿用原计划中的种子和执行次数，结果回写原测评':'按原方法及此任务已有的各种子创建新测评';
  }else{
   const state=evidenceStatus(item);
   set(row.children[1],repeat?`${item.seed??'—'} · ${repeat}`:item.seed??'—');
   set(row.children[2].firstElementChild,state.label);row.children[2].firstElementChild.dataset.tone=state.tone;
   set(row.children[3],duration(item.elapsed_s));row.dataset.selected=String(selected===index);
   const button=row.querySelector('[data-evidence-detail]');button.setAttribute('aria-expanded',String(selected===index));set(button,selected===index?'收起详情':'查看详情');
   if(repeat)button.setAttribute('aria-label',`${button.textContent} · ${taskName(item)} · ${attemptSeedLabel(item)}`);
   else button.removeAttribute('aria-label');
  }
 }
 function drawNative(){
  if(!job||native.hidden||!(native.open||native.hasAttribute('open')))return;
  const {official_episode_groups:batches=[],native_scores:scores=[]}=job.aggregate||{};
  const download='/api/lab/records/jobs/'+encodeURIComponent(job.id);
  for(const [selector,rows] of [['[data-native-batches]',batches],['[data-native-scores]',scores]]){
   const panel=native.querySelector(selector);panel.hidden=!rows?.length;if(panel.hidden)continue;
   updateEvidencePages(panel.querySelector('div'),rows,{context:job.id,
    rowMarkup:row=>evidenceMarkup(selector==='[data-native-scores]'?row:{
     '方法':methodName(job,row.method_id),definition:row.definition,planned_episodes:row.planned_episodes,
     valid_episodes:row.valid_episodes,successes:row.successes,mean_score:row.mean_score,
     completed_episode_success_rate:finite(row.completed_episode_success_rate)?(100*row.completed_episode_success_rate).toLocaleString('zh-CN',{maximumFractionDigits:2})+'%':null,
    },{download})});
  }
 }
 native.addEventListener('toggle',drawNative);
 function details(item,index){
  const state=evidenceStatus(item),active=evidenceLive.has(state.status),terminal=evidenceEnded.has(state.status);
  set(d('.evidence-detail-head strong'),`${taskName(item)} · ${attemptSeedLabel(item)}`);
  const phase=active?(phaseNames[item.phase]||'执行中'):terminal?'已结束':'未开始';
  piPanel.dataset.piContent=piPanel.dataset.piRun===item.run_id?piPanel.dataset.piContent||'':'';
  piPanel.dataset.piRun=item.run_id||'';
  actorDetail(piPanel,actor.get(item),round=>{if(job?.attempts?.[selected]?.run_id===item.run_id)onTimeline(selected,job.id,round,item.run_id);});
  const calls=item.timing?.inference_calls;
  [state.label,phase,Number.isInteger(item.round)?`第 ${item.round} 轮`:'—',Number.isInteger(calls)?`${calls} 次${active&&item.timing?.active_calls?` · ${item.timing.active_calls} 次进行中`:''}`:'—'].forEach((value,i)=>set(facts.children[i].lastElementChild,value));
  const reason=state.status==='timed_out'?`${item.limit_s?`达到单任务时限（${duration(item.limit_s)}）`:'达到单任务时限'}，本次未完成。`:state.status==='blocked'?'运行条件不足，本次未能完成评测。':state.key==='stopped'?'本次执行已停止，已产生的记录已保留。':item.error?'执行过程中出现异常，可展开下方原因查看。':state.key==='unverified'?'本次执行已结束，但没有有效的环境验收结果。':'';
  const provenance=item.retest_result?.job_id?'已用重测结果更新。旧结果保留在历史尝试。':'';
  d('.evidence-reason').hidden=!reason&&!provenance;
  set(d('.evidence-reason'),[provenance,reason].filter(Boolean).join(' '));
  d('[data-evidence-timeline]').disabled=!item.run_id;d('[data-evidence-result]').disabled=!item.run_id;
  retestAttempt.hidden=!canRetestAttempt(item);retestAttempt.disabled=evidenceLive.has(job.status);
  d('[data-evidence-timeline]').title=item.run_id?'查看此子任务的模型推理与工具调用':'尚未生成执行记录';d('[data-evidence-result]').title=item.run_id?'查看此子任务的结果及可用视频':'尚未生成执行记录';
  const hasError=!!item.error&&state.status!=='timed_out';
  const signature=JSON.stringify([job.id,index,state.key,hasError,!!item.previous_attempts?.length,!!item.official_results]);
  const extra=d('.evidence-extra');
  if(signature!==extraSignature){
   extraSignature=signature;extra.replaceChildren();
   function disclosure(kind,label){
    const box=el('details'),content=el('div');box.dataset.kind=kind;box.append(el('summary',label),content);extra.append(box);
    box.addEventListener('toggle',()=>drawExtras());return content;
   }
   if(hasError)disclosure('error',state.key==='stopped'?'查看停止原因':state.key==='blocked'?'查看阻塞原因':'查看异常原因');
   if(item.previous_attempts?.length){
    const body=disclosure('previous','历史尝试');
    body.addEventListener('click',event=>{
     if(event.target.closest('[data-ev-step]')){drawExtras();return;}
     const button=event.target.closest('[data-past-result]');if(!button)return;
     const id=job?.attempts?.[selected]?.previous_attempts?.[Number(button.dataset.pastResult)]?.run_id;if(id)onResult(id);
    });
   }
   if(item.official_results)disclosure('official','官方回合指标与分母');
  }
  drawExtras();
 }
 function drawExtras(){
  const item=job?.attempts?.[selected];if(!item||selected==null)return;
  const download='/api/lab/records/jobs/'+encodeURIComponent(job.id);
  for(const box of d('.evidence-extra').querySelectorAll('details[data-kind]')){
   const body=box.lastElementChild,kind=box.dataset.kind;
   if(kind==='previous')set(box.firstElementChild,'历史尝试 · '+item.previous_attempts.length+' 次');
   if(!box.open&&!box.hasAttribute('open'))continue;
   if(kind==='previous'){
    updateEvidencePages(body,item.previous_attempts,{context:job.id+'/'+selected,newestFirst:true,
     rowMarkup:(past,i)=>'<div class="evidence-previous"><span>第 '+(i+1)+' 次 · '+evidenceStatus(past).label+'</span>'+
      (past.run_id?'<button type="button" data-past-result="'+i+'">结果与视频</button></div><section class="pi-details" data-past-pi="'+i+'"></section>':'</div>')});
    for(const panel of body.querySelectorAll('[data-past-pi]')){
     const past=item.previous_attempts[Number(panel.dataset.pastPi)];
     actorDetail(panel,actor.get(past),round=>onTimeline(selected,job.id,round,past.run_id));
    }
   }
   if(kind==='error')set(body,evidenceMessage(item.error));
   if(kind==='official'){const markup=evidenceMarkup(item.official_results,{download});if(body._lastMarkup!==markup){body.innerHTML=markup;body._lastMarkup=markup;}}
  }
  watchActor();
 }
 function draw(){
  if(!job)return;
  methodOptions();statusSelect.hidden=view==='tasks';scope.hidden=!task||view==='tasks';set(scope.querySelector('span'),task?`当前任务：${task.name}`:'');
  tabs.forEach(button=>{const current=button.dataset.evidenceView===view;button.setAttribute('aria-selected',String(current));button.tabIndex=current?0:-1;set(button,`${button.dataset.evidenceView==='tasks'?'任务汇总':'逐次执行'} · ${job[button.dataset.evidenceView==='tasks'?'tasks':'attempts']?.length||0}`);});
  q('.evidence-content').setAttribute('aria-labelledby',`evidence-tab-${view}`);
  set(q('.evidence-total'),`${job.attempts?.length||0} 次计划执行`);
  set(q('.evidence-note'),view==='tasks'?'计划成功率 = 通过次数 / 计划次数；未验收不记为通过。':'选择一条记录查看原因、执行时间线与视频。');
  if(headerView!==view){headerView=view;thead.replaceChildren();const row=el('tr');for(const title of view==='tasks'?['任务 / 方法','已执行 / 计划','通过 / 有效评价','计划成功率','π0.5 动作','操作']:['任务 / 方法','种子 / 次数','执行状态','耗时','π0.5 动作','操作'])row.append(el('th',title));thead.append(row);}
  const rows=evidenceRows(job,view,{query:search.value,method:methodSelect.value,status:statusSelect.value,task:view==='attempts'?task:null});
  const pages=Math.max(1,Math.ceil(rows.length/pageSize));page=Math.min(page,pages-1);
  const visible=rows.slice(page*pageSize,(page+1)*pageSize),desired=[];
  visibleAttempts=view==='tasks'?visible.flatMap(({item})=>(job.attempts||[]).filter(a=>sameTask(a,item))):visible.map(({item})=>item);
  for(const {item,index} of visible){const row=rowNode(index);updateRow(row,item,index);desired.push(row);if(view==='attempts'&&selected===index){details(item,index);desired.push(detailRow);}}
  for(const node of [...tbody.children])if(!desired.includes(node))node.remove();
  desired.forEach((node,i)=>{if(tbody.children[i]!==node)tbody.insertBefore(node,tbody.children[i]||null);});
  q('.evidence-empty').hidden=rows.length>0;q('.evidence-table-wrap').hidden=!rows.length;
  set(q('.evidence-pagination>span'),rows.length?`${page*pageSize+1}–${Math.min((page+1)*pageSize,rows.length)} / ${rows.length} 条`:'0 条');
  set(q('.evidence-pagination output'),`${page+1} / ${pages}`);
  q('[data-evidence-page=prev]').disabled=page===0;q('[data-evidence-page=next]').disabled=page>=pages-1;
  native.hidden=!job.aggregate?.official_episode_groups?.length&&!job.aggregate?.native_scores?.length;
  if(!native.hidden)drawNative();
  watchActor();
 }
 return {update(value){
  job=value;host.hidden=!Array.isArray(job?.tasks)&&!Array.isArray(job?.attempts);if(host.hidden){actor.reset();jobId=null;return;}
  if(job.id!==jobId){actor.reset();native.open=false;native.removeAttribute('open');jobId=job.id;view=job.tasks?.length?'tasks':'attempts';page=0;selected=null;task=null;search.value='';statusSelect.value='all';methodSelect.value='';methodSignature='';extraSignature='';caches.tasks.clear();caches.attempts.clear();}
  draw();
 },destroy(){actor.reset();visibleObserver?.disconnect();doc.removeEventListener('click',actor.wake);doc.removeEventListener('visibilitychange',actor.wake);}};
}
