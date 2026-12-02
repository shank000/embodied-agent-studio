import './results_detail.css';
import {createEvaluationResults} from './evaluation_results.js';
import {selectRunVideo,runVideoMarkup,renderRunVideo} from './run_videos.js';
export {selectRunVideo,runVideoMarkup,renderRunVideo} from './run_videos.js';
import {renderTaskChoices,renderTaskGuide} from './task_library.js';
import {workspaceFetch as fetch} from './connection_state.js';
import {recordDisplayName} from '../web/portal/record_display.js';
import {taskGraphMarkup} from './task_graph.js';
import {renderExperimentCosts} from './experiment_costs.js';
import {focusTimelineRound,renderRoundTimeline} from './rounds.js';
import {callOutputState} from './call_output.js';
import {evidenceMarkup,evidenceMessage,toolEvidenceMarkup,renderEventJournal,updateEvidencePages} from './evidence_values.js';
import {setTaskDraft,syncTaskDraft} from './task_drafts.js';
import {computeRoboticsMetricsFallback,renderSingleRunRobotics} from './robotics_charts.js';
const $=selector=>document.querySelector(selector);
const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const names={agent:'视觉 Agent',smolvla:'SmolVLA',lerobot:'π 系列 / LeRobot',vla:'自定义 VLA',wam:'自定义 WAM'};
const statuses={idle:'等待任务',loading:'加载模型',preparing:'准备实验',observing:'采集观察',thinking:'策略推理',executing:'执行动作',repairing:'故障暂停 / 正在诊断',repair_paused:'故障暂停 / 等待处理',retrying:'重试当前轮',verifying:'环境核验中',replan:'未通过核验 / 重新决策',unverified:'未通过环境验收',verified:'评价器确认成功',model_done:'模型自报完成（非验收）',blocked:'无法继续',error:'运行错误',failed:'执行失败',stopped:'已停止',cancelled:'已取消',canceled:'已取消',interrupted:'服务中断',returned:'已返回',round_complete:'本轮结束',limit:'达到上限',running:'运行中',complete:'实验结束',unfinished:'未结束'};
statuses.imported='已导入外部结果';
let context, catalog, configs={}, lastGeneration=-1, lastRows='', lastPolicy='', currentPage='workspace', runs=[], selectedRun='',resultsOffset=0,resultsHasMore=true,analysisCatalog=[],refreshingResults=false,lastResultRefresh=0,lastRunStates='';
let catalogRequest=0,lastTaskContext='',latestResearchState=null;
let selectedResult=null,resultsGeneration=0,detailGeneration=0,analysisGeneration=0,analysisCatalogGeneration=0,hasAnalysisResults=false,resultMutationPending=false,lastDetailKey='';
let analysisCatalogLoading=false,analysisCatalogLoaded=false,analysisCatalogError='',analysisRunning=false;
const checkedResults=new Set();
let batchDeleteIds=[];
let pricingState=null,pricingLoading=false,pricingRefreshing=false,lastPricingCheck=0,pricingGeneration=0,pricingError='',pricingErrorIsManual=false;
const RESULTS_PAGE_SIZE=100;
let evaluationResults, recordMode='batches', resultsTab='records', analysisMode='compare';
let pendingResultRound=null;

function openResultRound({runId,round}){
  if(typeof runId!=='string'||!/^[\w.:-]{1,160}$/.test(runId)
    ||!Number.isInteger(round)||round<1||round>9999999)return;
  const hash='#/logs/run/'+encodeURIComponent(runId)+'/execution/round/'+round;
  if(window.location.hash!==hash)window.location.hash=hash;
  else{
    pendingResultRound={runId,round};
    applyResultRoundFocus();
  }
}

function applyResultRoundFocus(){
  if(!pendingResultRound)return;
  const {runId,round}=pendingResultRound;
  const hash='#/logs/run/'+encodeURIComponent(runId)+'/execution/round/'+round;
  if(window.location.hash!==hash){pendingResultRound=null;return;}
  const timeline=$('#result-round-timeline');
  if(selectedRun===runId&&!timeline.closest('[hidden]')&&focusTimelineRound(timeline,runId,round))pendingResultRound=null;
}

function showRecordMode(mode){
  recordMode=mode;
  $('#results-batches-mode').setAttribute('aria-pressed',String(mode==='batches'));
  $('#results-runs-mode').setAttribute('aria-pressed',String(mode==='runs'));
  $('#evaluation-batches-root').hidden=mode!=='batches';
  $('#results-run-records').hidden=mode!=='runs';
  if(mode==='batches')void evaluationResults.load();
  else{
    if(!runs.length)void refreshLogs();
    void refreshPricingStatus();
  }
}

function showAnalysisMode(mode){
  analysisMode=mode;
  $('#results-compare-mode').setAttribute('aria-pressed',String(mode==='compare'));
  $('#results-legacy-mode').setAttribute('aria-pressed',String(mode==='legacy'));
  $('#evaluation-compare-root').hidden=mode!=='compare';
  $('#results-legacy-analysis').hidden=mode!=='legacy';
  if(mode==='legacy'&&!analysisCatalogLoaded&&!analysisCatalogLoading)void refreshAnalysisCatalog();
}

function showResultsTab(tab){ 
  resultsTab=tab;
  for(const name of ['records','analysis']){
    const selected=name===tab;
    $(`#results-${name}-tab`).setAttribute('aria-selected',String(selected));
    $(`#results-${name}-tab`).classList.toggle('selected',selected);
    $(`#results-${name}-panel`).hidden=!selected;
  }
  if(tab==='records')showRecordMode($('#logs-view').dataset.routeView==='run'?'runs':'batches');
  else showAnalysisMode(analysisMode);
}

async function request(path,payload,method=payload===undefined?'GET':'POST'){
  const response=await fetch(`/api/${path}`,{method,...(payload===undefined?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})});
  const data=await response.json();
  if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:Array.isArray(data.detail)?data.detail.map(e=>e.msg).join('；'):'请求失败');
  return data;
}
const metric=value=>typeof value==='number'&&Number.isFinite(value)?value:null;
const numberText=value=>metric(value)==null?'—':value.toLocaleString('zh-CN',{maximumFractionDigits:2});
const secondsText=value=>metric(value)==null?'—':`${Number(value).toFixed(2)} s`;
const evaluationOutcome=(evaluation,success)=>typeof success==='boolean'?success:evaluation?.success;
const evaluationOutcomeText=value=>value===true?'环境验收通过':value===false?'未通过环境验收':'未记录环境验收';
function evaluationValue(value,unit=''){
  if(value&&typeof value==='object')return evidenceMarkup(value);
  const text=value==null?'未记录':typeof value==='number'&&Number.isFinite(value)?value.toLocaleString('zh-CN',{maximumFractionDigits:6}):typeof value==='boolean'?value?'是':'否':String(value);
  return escape(text)+(value==null||!unit?'':` ${escape(unit)}`);
}
export function evaluationEvidenceMarkup(evaluation,{success}={}){
  if(!evaluation)return '<p class="evaluation-note">未记录环境评价证据；模型自报完成不能作为任务成功依据。</p>';
  const result=evaluationOutcome(evaluation,success),source=evaluation.source==='mujoco_privileged_state'?'MuJoCo 特权状态':evaluation.source||'来源未记录',checks=Array.isArray(evaluation.checks)?evaluation.checks:[],reasons=Array.isArray(evaluation.failure_reasons)?evaluation.failure_reasons:[];
  const hold=metric(evaluation.hold_s),required=metric(evaluation.required_hold_s),sim=metric(evaluation.evaluated_at_sim_s);
  const q=metric(typeof evaluation.q_score==='object'?evaluation.q_score?.final:evaluation.q_score);
  return `${q==null?'':`<p class="evaluation-note">原生目标完成 Q：<strong>${q.toFixed(3)}</strong> / 完整成功单独判定，部分得分不等于成功。</p>`}<p class="evaluation-note">评价来源：${escape(source)} / 版本 ${escape(evaluation.version||'未记录')}${sim==null?'':` / 仿真时刻 ${sim.toFixed(3)} s`}。物体与关节真值用于独立验收。</p>${hold==null&&required==null?'':`<p class="evaluation-hold">条件连续满足 <strong>${hold==null?'未记录':hold.toFixed(3)} / ${required==null?'未记录':required.toFixed(3)} s</strong>${evaluation.currently_satisfied===true&&result!==true?' / 正在等待稳定性验收':''}</p>`}${checks.length?`<div class="evaluation-table-wrap"><table class="evaluation-checks"><thead><tr><th>验收条件</th><th>实际值</th><th>要求</th><th>结果</th></tr></thead><tbody>${checks.map(check=>`<tr><td>${escape(check.label||check.key)}</td><td>${evaluationValue(check.actual,check.unit)}</td><td>${evaluationValue(check.expected)}</td><td><span class="evaluation-check ${check.passed===true?'passed':check.passed===false?'failed':'unknown'}">${check.passed===true?'通过':check.passed===false?'未通过':'未评价'}</span></td></tr>`).join('')}</tbody></table></div>`:'<p class="evaluation-note">这条历史记录没有逐项判据与测量值。</p>'}${reasons.length?`<ul class="evaluation-failures">${reasons.map(reason=>`<li>${escape(reason)}</li>`).join('')}</ul>`:''}${evaluation.ever_success===true&&result!==true?'<p class="evaluation-note">过程中曾满足成功条件，但当前状态未通过验收；最终结果以结束时的环境证据为准。</p>':''}`;
}
// Select and format existing measurements only; the evaluator owns all verdicts.
export function sceneEvidenceSummaryMarkup(evaluation){
  if(!evaluation)return '';
  const checks=(Array.isArray(evaluation.checks)?evaluation.checks:[]).filter(check=>check&&typeof check==='object'&&!Array.isArray(check));
  const field=(...keys)=>{const key=keys.find(key=>Object.hasOwn(evaluation,key));return key===undefined?undefined:evaluation[key];};
  const hold=field('hold_seconds','hold_s'),required=field('required_hold_seconds','required_hold_s');
  const originalHold=checks.find(check=>check.key==='hold_duration');
  // Prefer the native check (including its original passed flag), when present.
  // Fallback time fields have no synthetic passed flag or calculated threshold.
  const holdCheck=originalHold||((hold!=null||required!=null)?{label:'条件持续满足时间',actual:hold,expected:required,unit:'s'}:null);
  const unmet=checks.filter(check=>check.passed===false);
  // Do not fill slots with successful generic validity checks. If only hold is
  // unmet, show only hold. Otherwise select actual numeric measurements.
  const ranked=(unmet.length?unmet:checks.filter(check=>metric(check.actual)!==null))
    .filter(check=>check!==originalHold).sort((a,b)=>Number(metric(b.actual)!==null)-Number(metric(a.actual)!==null));
  const items=ranked.slice(0,holdCheck?2:3);if(holdCheck)items.push(holdCheck);
  const value=(item,key)=>{const raw=item[key],unit=typeof item.unit==='string'?item.unit:'';
    // Short live readout only. The original values and evaluator verdict stay in evidence.
    if(unit==='m'){
      const match=typeof raw==='string'?raw.trim().match(/^([<>]=?|≥|≤|=)?\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)\s*(?:m)?$/i):null;
      const numeric=typeof raw==='number'?raw:match?Number(match[2]):NaN;
      if(Number.isFinite(numeric))return `${match?.[1]?escape(match[1])+' ':''}${(numeric*1000).toLocaleString('zh-CN',{maximumFractionDigits:1})} mm`;
    }
    return evaluationValue(raw,typeof raw==='string'&&unit&&raw.trim().endsWith(unit)?'':unit);};
  return items.map(item=>`<div class="${item.passed===false?'pending':item.passed===true?'passed':'unknown'}"><dt>${escape(item.label||item.key||'验收条件')}</dt><dd><strong>${value(item,'actual')}</strong><span>要求 ${value(item,'expected')}</span></dd></div>`).join('');
}
export function renderSceneEvaluation(evaluation,snapshot){
  $('#evaluation-name').textContent=evaluation?.name||'场景任务评价';$('#evaluation-criterion').textContent=evaluation?.criterion||'等待环境返回任务判据。';
  // Live presentation only; historical evaluationOutcome/records are unchanged.
  // A retained snapshot cannot certify the current scene after disconnect/load.
  const result=$('#evaluation-result'),expected=snapshot?.backend?.evaluator_source;
  const invalid=snapshot?.evaluation_valid===false||evaluation?.valid===false||Boolean(evaluation?.error)||Boolean(expected&&evaluation?.source!==expected);
  const unavailable=snapshot?.ready===false;
  const pending=Boolean(snapshot?.backend_switching)||(!evaluation&&!snapshot?.error);
  const valid=!pending&&snapshot?.ready===true&&!invalid&&Boolean(expected)&&evaluation?.source===expected&&typeof evaluation?.success==='boolean';
  const tone=pending?'':unavailable||invalid?'error':valid?(evaluation.success?'success':'pending'):'';
  result.textContent=pending?'等待环境评价':tone==='error'?'当前评价不可用':valid?(evaluation.success?'环境验收通过':'条件未满足'):'未记录环境验收';
  result.title=String(evaluation?.error||snapshot?.error||result.textContent);
  for(const state of ['success','pending','error'])result.classList.toggle(state,tone===state);
  const stages=$('#evaluation-stages');if(stages){const graphKey=JSON.stringify(evaluation?.task_graph??null);if(stages.dataset.graphKey!==graphKey){stages.dataset.graphKey=graphKey;stages.innerHTML=taskGraphMarkup(evaluation?.task_graph);}}
  const evidence=$('#evaluation-evidence'),key=JSON.stringify(evaluation??null);if(evidence.dataset.evaluationKey!==key){evidence.dataset.evaluationKey=key;evidence.innerHTML=evaluationEvidenceMarkup(evaluation);}
  const summary=$('#evaluation-summary');if(summary){
    const summaryKey=JSON.stringify([valid,evaluation]);
    if(summary.dataset.evaluationKey!==summaryKey){summary.dataset.evaluationKey=summaryKey;summary.innerHTML=valid?sceneEvidenceSummaryMarkup(evaluation):'';summary.hidden=!summary.innerHTML;}
  }
}
export function completionVerificationMarkup(records){
  if(!records.length)return '<p class="evaluation-note">未记录模型完成声明的环境核验事件；这不代表模型声明已被接受。</p>';
  return records.map(record=>{const entry=record.data||record,accepted=entry.accepted===true,label=accepted?'环境接受':entry.accepted===false?'环境拒绝':'未记录核验结果';return `<details class="completion-verification"><summary>第 ${escape(entry.round??entry.step??'?')} 轮 / 模型完成声明 / <span class="evaluation-check ${accepted?'passed':entry.accepted===false?'failed':'unknown'}">${label}</span></summary>${entry.model_claim?`<p class="evaluation-note">模型声明：${escape(entry.model_claim)}</p>`:''}${entry.message?`<p class="evaluation-note">${escape(entry.message)}</p>`:''}${record.timestamp?`<p class="evaluation-note">${escape(record.timestamp)}</p>`:''}${evaluationEvidenceMarkup(entry.evaluation,{success:entry.accepted})}</details>`;}).join('');
}
function renderResultCompletion(analysis,run,events){
  const metrics=analysis.metrics??run.metrics,evaluation=metrics?.evaluation||analysis.evaluation,success=typeof metrics?.success==='boolean'?metrics.success:undefined;
  $('#result-evaluation').hidden=false;$('#result-evaluation-result').textContent=evaluationOutcomeText(success);$('#result-evaluation-result').classList.toggle('success',success===true);
  const evidence=$('#result-evaluation-evidence'),key=JSON.stringify([evaluation,success]);if(evidence.dataset.evaluationKey!==key){evidence.dataset.evaluationKey=key;evidence.innerHTML=taskGraphMarkup(evaluation?.task_graph)+evaluationEvidenceMarkup(evaluation,{success});}
  const complete=Array.isArray(analysis.completion_verifications),records=complete?analysis.completion_verifications:events.filter(event=>event.event==='completion_verification');
  const verifications=$('#result-completion-verifications'),verificationKey=JSON.stringify(records);if(verifications.dataset.verificationKey!==verificationKey){verifications.dataset.verificationKey=verificationKey;verifications.innerHTML=completionVerificationMarkup(records);}$('#result-completion-note').textContent=complete?'逐条保留模型完成声明与环境的接受／拒绝结果。':'此处读取最近 50 条公开事件；完整核验过程请下载 JSONL。历史模型自报完成不作为成功验收。';
}
export function renderRunTimer(container,run){
  if(!container)return;const timing=run?.timing||{},wall=metric(timing.elapsed_wall_s)??metric(run?.elapsed_s)??metric(run?.metrics?.wall_time_s),inference=metric(timing.inference_elapsed_s);
  container.hidden=wall==null&&inference==null;if(container.hidden)return;
  const current=metric(timing.current_inference_s),activeCalls=metric(timing.active_calls);
  const activeRequests=metric(timing.active_request_calls)??activeCalls,activeSessions=metric(timing.active_session_calls)??0,unknown=metric(timing.inference_unknown_calls)??0;
  const partial=unknown>0||activeSessions>0,knownTime=partial&&inference===0?'未返回':secondsText(inference),timeLabel=partial&&inference>0?'已知调用耗时':'模型调用';
  const idleInference=(metric(timing.inference_calls)??0)>0||inference>0?'当前无进行中的推理请求':'暂无推理请求';
  const activity={repairing:'故障暂停 / 正在诊断',repair_paused:'故障暂停',retrying:'重试当前轮'}[run?.status]||'运行中';
  const compact=['agent-run-time','policy-run-time'].includes(container.id);
  const requestWait=compact?(run?.active&&activeRequests>0&&current!=null?`<span class="timer-request">当前请求等待 <strong>${secondsText(current)}</strong>${activeRequests>1?` / ${activeRequests} 个并发请求`:''}</span>`:'')
    :activeRequests>0?`<span>当前请求等待 <strong>${current==null?'未返回':secondsText(current)}</strong>${activeRequests>1?` / ${activeRequests} 个并发请求`:''}</span>`:activeSessions>0?'':`<span>${idleInference}</span>`;
  const metricValue=text=>text.endsWith(' s')?`<strong>${text.slice(0,-2)}<small> s</small></strong>`:`<strong>${text}</strong>`;
  const metrics=compact?`<span class="timer-metric"><span class="timer-label">实验用时</span>${metricValue(secondsText(wall))}</span><span class="timer-metric" title="包含网络、排队与服务处理时间；未提供的计时保留未知"><span class="timer-label">${timeLabel}</span>${metricValue(knownTime)}</span>`:`<span>墙钟 <strong>${secondsText(wall)}</strong></span><span title="包含网络、排队与服务处理时间；未提供的计时保留未知">${timeLabel} <strong>${knownTime}</strong></span>`;
  if(compact){
    if(!container.querySelector('.timer-call-detail'))container.innerHTML='<span class="timer-metric timer-wall"><span class="timer-label">实验用时</span><span class="timer-value"></span></span><span class="timer-metric timer-cumulative" title="包含网络、排队与服务处理时间；未提供的计时保留未知"><span class="timer-label"></span><span class="timer-value"></span></span><details class="timer-call-detail"><summary title="包含网络、排队与服务处理时间；未提供的计时保留未知">调用计时</summary><div class="timer-detail-body"></div></details><span class="timer-notes"></span>';
    const detail=container.querySelector('.timer-call-detail'),runKey=String(run?.run_id??'');
    if(container.dataset.timerRun!==runKey){detail.open=false;container.dataset.timerRun=runKey;}
    container.querySelector('.timer-wall .timer-value').innerHTML=metricValue(secondsText(wall));
    container.querySelector('.timer-cumulative .timer-label').textContent=timeLabel;
    container.querySelector('.timer-cumulative .timer-value').innerHTML=metricValue(knownTime);
    detail.hidden=!requestWait;detail.querySelector('.timer-detail-body').innerHTML=requestWait;
    const notes=container.querySelector('.timer-notes');notes.innerHTML=`${activeSessions>0&&run?.active?'<span>Harness 会话进行中 / 请求级耗时未返回</span>':''}${unknown>0?`<span>${unknown} 项调用计时未返回</span>`:''}`;notes.hidden=!notes.textContent;
    return;
  }
  container.innerHTML=`${metrics}${requestWait}${activeSessions>0&&(!compact||run?.active)?'<span>Harness 会话进行中 / 请求级耗时未返回</span>':''}${unknown>0?`<span>${unknown} 项调用计时未返回</span>`:''}${run?.active&&!compact?`<span class="timer-active">${activity}</span>`:''}`;
}
export function metricChartMarkup(points,title,xLabel='轮次 / 调用'){
  const values=points.map(point=>metric(point.value));if(!points.length||values.every(value=>value==null))return '<p class="empty-state">没有返回可绘制的真实数值。</p>';
  const width=640,height=265,left=65,right=20,top=20,bottom=58,plotWidth=width-left-right,plotHeight=height-top-bottom,max=Math.max(...values.filter(value=>value!=null),0)||1;
  const x=index=>left+(points.length===1?plotWidth/2:index/(points.length-1)*plotWidth),y=value=>top+plotHeight-value/max*plotHeight;
  let grid='',paths='',dots='',labels='',segment=[];
  for(let tick=0;tick<=4;tick++){const value=max*tick/4,py=y(value),label=value===0?'0':Number(value.toPrecision(3)).toLocaleString('zh-CN');grid+=`<line x1="${left}" y1="${py}" x2="${width-right}" y2="${py}"/><text x="${left-10}" y="${py+4}" text-anchor="end">${escape(label)}</text>`;}
  const flush=()=>{if(segment.length>1)paths+=`<polyline points="${segment.join(' ')}"/>`;segment=[];};
  values.forEach((value,index)=>{if(value==null){flush();return;}segment.push(`${x(index)},${y(value)}`);dots+=`<circle cx="${x(index)}" cy="${y(value)}" r="4"><title>${escape(points[index].label)}：${escape(numberText(value))}</title></circle>`;});flush();
  const ticks=[...new Set(Array.from({length:Math.min(6,points.length)},(_,index)=>Math.round(index*(points.length-1)/Math.max(1,Math.min(6,points.length)-1))))];
  for(const index of ticks)labels+=`<text x="${x(index)}" y="${height-bottom+23}" text-anchor="middle">${escape(points[index].shortLabel||points[index].label)}</text>`;
  return `<svg class="metric-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escape(title)}"><title>${escape(title)}</title><g class="chart-grid">${grid}</g><g class="chart-series">${paths}${dots}</g><g class="chart-labels">${labels}<text x="${left+plotWidth/2}" y="${height-8}" text-anchor="middle">${escape(xLabel)}</text></g></svg>`;
}
function options(select,items,value){select.replaceChildren(...items.map(item=>{const option=document.createElement('option');option.value=item.id;option.disabled=item.supported===false;option.title=option.disabled?(item.reason||'当前运行环境暂不支持'):'';option.textContent=item.name+(option.disabled?(item.compatibility_code==='material_migration'?'（材料迁移未完成）':'（当前环境不可用）'):'');return option;}));if(value)select.value=value;}
function tasksFor(sceneId,select,taskId){const scene=catalog.scenes.find(s=>s.id===sceneId);if(renderTaskChoices(catalog,sceneId,select,taskId,updateSceneInfo))return;options(select,scene.tasks.map(id=>({id,...catalog.tasks[id]})),scene.tasks.includes(taskId)?taskId:scene.tasks[0]);}
function selectedTaskBlock(){
  return [catalog?.scenes.find(scene=>scene.id===$('#scene-select').value),catalog?.tasks[$('#task-select').value]].find(item=>item?.supported===false);
}
function sceneInstanceRange(){
  if(catalog?.engine_id!=='omnigibson')return null;
  const scene=catalog.scenes.find(s=>s.id===$('#scene-select').value),instances=scene?.instances?.[$('#task-select').value]||[];
  return {min:0,max:instances.length-1,count:instances.length};
}
function sceneDescription(scene){
  const task=catalog?.tasks?.[$('#task-select').value];
  // Only reformat the platform-owned RoboDojo metadata join. Never rewrite
  // arbitrary descriptions, raw criteria, instructions or failure reasons.
  if(catalog?.engine_id==='robodojo'&&typeof task?.dimension==='string'&&typeof task?.criterion==='string'&&scene.description===`${task.dimension} · ${task.criterion}`){
    return `${task.dimension} / ${task.criterion}`;
  }
  return scene.description;
}
function updateSceneInfo(){
  if(!catalog)return;
  const scene=catalog.scenes.find(s=>s.id===$('#scene-select').value),budget=catalog.tasks[$('#task-select').value]?.task_spec?.recommended_budget,range=sceneInstanceRange(),input=$('#scene-seed');
  input.min='0';input.max=String(range?Math.max(0,range.max):4294967295);
  input.title=range?'预采样实例索引，不是随机生成种子；范围由当前场景任务的已安装实例决定。':'';
  if(range&&(!Number.isInteger(Number(input.value))||Number(input.value)<0||Number(input.value)>range.max))input.value='0';
  const instanceNote=range?(range.count?` 已安装 ${range.count} 个预采样实例；布局种子选择实例索引 0–${range.max}。`:' 尚未安装此场景任务的预采样实例，暂不能应用。'):'';
  $('#scene-description').textContent=(selectedTaskBlock()?.reason||sceneDescription(scene))+instanceNote+(budget?` 建议仿真预算 ${budget.sim_seconds} 秒。`:'');$('#task-budget-apply').hidden=!budget;
  const locked=researchControlsLocked||$('#reset').disabled;
  renderTaskGuide(catalog.tasks[$('#task-select').value],locked);
  input.disabled=locked||range?.count===0;$('#apply-scene').disabled=locked||range?.count===0||!!selectedTaskBlock();
}
function updateCompareCriterion(){if(catalog){const task=catalog.tasks[$('#compare-task').value],budget=task?.task_spec?.recommended_budget;$('#comparison-criterion').textContent=(task?.criterion||'')+(budget?` 建议仿真预算${budget.sim_seconds}秒，请核对上方时限。`:'');}}
function fillTask(){
  if(!catalog)return;
  const task=catalog.tasks[$('#task-select').value],state=latestResearchState;
  const loaded=state?.backend?.engine_id===catalog.engine_id&&state?.scene_id===$('#scene-select').value&&state?.evaluation?.task_id===$('#task-select').value&&state?.seed===Number($('#scene-seed').value);
  if(catalog.engine_id==='robocasa365'&&!loaded){context.toast?.('请先应用场景，生成本次任务的具体指令。');return;}
  const instruction=(loaded?state.evaluation?.instruction:null)||task?.instruction;
  if(instruction){setTaskDraft($('#command'),instruction);setTaskDraft($('#policy-task'),instruction);}
}
let policyRobot=null,researchControlsLocked=true,environmentDiscrete=false,pairedStateSupported=true,policyControlTimestep=null,policyControlEngine=null;
function formatTimestep(value){return Number(Number(value).toPrecision(10));}
function policyTimingExamples(dt){
  if(Math.abs(dt-1/30)<1e-6)return '0.1、0.2';
  return `${formatTimestep(dt)}、${formatTimestep(dt*2)}`;
}
function policyTimingError(value){
  if(!policyControlTimestep)return '';
  const dt=Number(value),multiple=dt/policyControlTimestep;
  const engineLabel=policyControlEngine==='omnigibson'?'OmniGibson':'RoboDojo';
  return Number.isFinite(dt)&&multiple>=1&&Math.abs(multiple-Math.round(multiple))<1e-6?'':`${engineLabel} 动作间隔须为原生控制周期 ${formatTimestep(policyControlTimestep)} 秒的正整数倍（如 ${policyTimingExamples(policyControlTimestep)} 秒）。当前为 ${value??'未配置'} 秒，请修改策略配置。`;
}
function updatePolicyTimingField(){
  const input=$('#policy-config-dt');
  if(!policyControlTimestep){input.min='0.02';input.step='0.01';input.title='';return;}
  const repeating=Math.abs(Math.round(policyControlTimestep*1000)/1000-policyControlTimestep)>1e-9;
  input.min=String(formatTimestep(policyControlTimestep));
  input.step=repeating?'any':String(formatTimestep(policyControlTimestep));
  input.title=`必须为 ${formatTimestep(policyControlTimestep)} 秒的正整数倍（如 ${policyTimingExamples(policyControlTimestep)} 秒）。策略服务输出 dt_s 也须遵守此周期。`;
}
function updatePolicySummary(){const kind=$('#policy-kind').value;$('#policy-model-name').textContent=configs[kind]?.model||names[kind];updatePolicyAvailability();}
function updatePolicyModelOptions(catalog=[]){
  const list=$('#policy-model-options');if(!list)return;
  list.replaceChildren();
  for(const item of catalog.filter(item=>item?.installed&&item?.path)){
    const option=document.createElement('option');
    option.value=item.path;
    option.label=`${item.label} · ${item.profile}`;
    list.append(option);
  }
}
function updatePolicyAvailability(robot=policyRobot,locked=researchControlsLocked){
  const supported=robot==='so101',select=$('#policy-kind'),option=[...(select.options||[])].find(item=>item.value==='smolvla'),localOption=[...(select.options||[])].find(item=>item.value==='lerobot');
  if(option)option.disabled=!supported;
  if(localOption)localOption.disabled=!['arx_x5','so101'].includes(robot);
  const config=configs[select.value],entry=select.value==='lerobot'?(config?.catalog||[]).find(item=>item.path===config.model||item.repo===config.model):null;
  const modelIncompatible=select.value==='lerobot'&&entry?.compatible===false;
  const incompatible=select.value==='smolvla'&&!supported||select.value==='lerobot'&&!['arx_x5','so101'].includes(robot)||modelIncompatible,timingError=config?policyTimingError(config.dt_s):'';
  $('#policy-start').disabled=locked||incompatible||environmentDiscrete||!!timingError;$('#policy-one-chunk').disabled=locked||incompatible||environmentDiscrete||!!timingError;
  $('#policy-model-note').textContent=`${names[select.value]} 通过你配置的推理服务预测动作。${config?.endpoint?'接口已配置。':'尚未配置接口。'}`;
  if(select.value==='smolvla')$('#policy-model-note').textContent=supported?'默认 SmolVLA 映射 SO-101，基础权重未在当前场景微调。':`默认 SmolVLA 仅适配 SO-101，当前机器人${robot?'为 '+robot:'尚未连接'}，不能执行。可切换机器人，或自行配置匹配本体的 VLA / WAM。`;
  else if(select.value==='lerobot')$('#policy-model-note').textContent=modelIncompatible?entry.reason:(['arx_x5','so101'].includes(robot)?'本地 LeRobot 检查点已适配当前机器人。':'本地 LeRobot 仅适配双 X5 与 SO-101。')+' 请选择已下载的检查点；权重来源和微调范围以检查点为准。';
  if(environmentDiscrete)$('#policy-model-note').textContent='当前环境使用文字或离散命令，请在工作台使用 Agent 或原生命令。连续动作 VLA / WAM 不适用于此动作协议。';
  else if(!incompatible&&timingError)$('#policy-model-note').textContent+=' '+timingError;
}
function availableComparisonMethods(){return [...document.querySelectorAll('input[name="method"]:checked')].filter(input=>!input.disabled).map(input=>input.value);}
function updateComparisonAvailability(locked=researchControlsLocked){
  const robot=$('#compare-robot').value,smolvla=document.querySelector('input[name="method"][value="smolvla"]'),supported=robot==='so101';
  if(smolvla)smolvla.disabled=locked||!supported;
  const methods=availableComparisonMethods();$('#compare-start').disabled=locked||methods.length<2||environmentDiscrete||!pairedStateSupported;
  let note=$('#comparison-method-note');
  if(!note){note=document.createElement('p');note.id='comparison-method-note';note.className='research-note';note.setAttribute('role','status');document.querySelector('.comparison-methods').after(note);}
  const message=environmentDiscrete?'当前比较器使用连续机械臂动作协议。此文字或离散环境请先使用工作台 Agent 单次实验，结果保存在实验记录中。':!pairedStateSupported?'当前环境未提供可恢复检查点，暂不支持从同一物理状态开始的配对比较。可运行单次 Agent / 策略实验并保存结果。':[supported?'':`默认 SmolVLA 仅适配 SO-101；当前待跑机器人为 ${robot||'未选择'}，此方法不参与比较。`,methods.length<2?'请至少选择两种当前机器人可执行的方法；自定义 VLA / WAM 需先配置匹配接口。':`已选择 ${methods.length} 种方法`].filter(Boolean).join(' ');
  if(note.textContent!==message)note.textContent=message;
}
function changePage(page){currentPage=page;for(const name of ['workspace','rsi','comparison','logs','benchmarks','manual','lab','skills','model-api','routing']){const view=$(`#${name}-view`);if(view)view.hidden=name!==page;}document.querySelectorAll('[data-page]').forEach(button=>button.classList.toggle('selected',button.dataset.page===page));}

export async function reloadResearchCatalog(expectedEngine){
  const version=++catalogRequest,next=await request('scenes'),active=context?.getState?.();
  if(version!==catalogRequest||(expectedEngine&&next.engine_id!==expectedEngine)||(active?.backend?.engine_id&&next.engine_id!==active.backend.engine_id))return false;
  catalog=next;lastGeneration=-1;
  for(const selector of ['#scene-select','#compare-scene'])options($(selector),catalog.scenes,catalog.scenes[0]?.id);
  const scene=catalog.scenes[0]?.id;if(!scene)return;
  tasksFor(scene,$('#task-select'));tasksFor(scene,$('#compare-task'));updateSceneInfo();updateCompareCriterion();
  return true;
}

export async function initResearch(callbacks){
  context=callbacks;
  evaluationResults=createEvaluationResults({
    recordsHost:$('#evaluation-batches-root'),analysisHost:$('#evaluation-compare-root'),
    onBrowse:()=>$('#results-records-tab').click(),
    onCompare:()=>{analysisMode='compare';$('#results-analysis-tab').click();},
    onOpenRun:run_id=>window.dispatchEvent(new CustomEvent('embodiworks:open-result',{detail:{run_id}})),
    onOpenRound:openResultRound,
  });
  renderAnalysisCatalogStatus();
  document.addEventListener('tieract:focus-result-round',event=>{
    pendingResultRound=event.detail;
    applyResultRoundFocus();
  });
  window.addEventListener('embodiworks:open-result',event=>{
    const run_id=event.detail?.run_id;
    if(!run_id)return;
    changePage('logs');
    showResultsTab('records');
    if(recordMode!=='runs')showRecordMode('runs');
    void showRun({run_id});
  });
  document.querySelectorAll('[data-page]').forEach(button=>button.addEventListener('click',()=>changePage(button.dataset.page)));
  $('#policy-tab').addEventListener('click',()=>context.selectTab('policy'));
  $('#task-select').addEventListener('change',updateSceneInfo);
  $('#task-budget-apply').addEventListener('click',()=>{const b=catalog?.tasks[$('#task-select').value]?.task_spec?.recommended_budget;if(!b)return;$('#agent-sim-budget').value=b.sim_seconds;$('#policy-time-limit').value=b.sim_seconds;context.toast?.(`已将Agent与策略仿真预算设为${b.sim_seconds}秒；模型轮数请另行核对。`);});
  $('#scene-select').addEventListener('change',()=>{tasksFor($('#scene-select').value,$('#task-select'));updateSceneInfo();});
  $('#compare-scene').addEventListener('change',()=>{tasksFor($('#compare-scene').value,$('#compare-task'));updateCompareCriterion();});
  $('#compare-task').addEventListener('change',updateCompareCriterion);
  $('#compare-robot').addEventListener('change',()=>updateComparisonAvailability());
  document.querySelectorAll('input[name="method"]').forEach(input=>input.addEventListener('change',()=>updateComparisonAvailability()));
  $('#use-task').addEventListener('click',fillTask);
  $('#apply-scene').addEventListener('click',async()=>{const input=$('#scene-seed'),seed=Number(input.value),range=sceneInstanceRange();if(!input.value.trim()||!Number.isInteger(seed)||seed<0||seed>(range?.max??4294967295)){context.toast(range?`请选择当前场景任务的预采样实例索引 0–${range.max}。`:'请填写有效的非负整数布局种子。');return;}const result=await context.operate({action:'scene',scene_id:$('#scene-select').value,task_id:$('#task-select').value,seed});if(result)fillTask();});
  $('#policy-kind').addEventListener('change',updatePolicySummary);
  $('#policy-form').addEventListener('submit',event=>{event.preventDefault();startPolicy(false);});
  $('#policy-one-chunk').addEventListener('click',()=>startPolicy(true));
  $('#policy-stop').addEventListener('click',async()=>{try{await request('policy/stop',{});}catch(error){context.toast(error.message);}});
  $('#policy-settings').addEventListener('click',openPolicySettings);
  $('#close-policy-config').addEventListener('click',()=>$('#policy-config-dialog').close());
  $('#policy-config-form').addEventListener('submit',savePolicySettings);
  $('#comparison-form').addEventListener('submit',async event=>{
    event.preventDefault();
    try{
      const seedText=$('#compare-seeds').value.trim();
      if(!/^\d+(\s*[,，]\s*\d+)*$/.test(seedText))throw new Error('请填写整数种子，用逗号分隔。');
      const methods=availableComparisonMethods();if(methods.length<2)throw new Error('请至少选择两种当前机器人可执行的方法；默认 SmolVLA 仅适配 SO-101。');
      await request('comparison/start',{engine_id:catalog?.engine_id||'mujoco',robot:$('#compare-robot').value,scene_id:$('#compare-scene').value,task_id:$('#compare-task').value,
        seeds:seedText.split(/[,，]/).map(Number),methods,max_sim_time_s:Number($('#compare-limit').value),record_video:$('#compare-record-video').checked});
    }catch(error){context.toast(error.message);$('#comparison-message').textContent=error.message;}
  });
  $('#compare-stop').addEventListener('click',async()=>{try{await request('comparison/stop',{});}catch(error){context.toast(error.message);}});
  $('#refresh-logs').addEventListener('click',()=>{
    if(resultsTab==='analysis'&&analysisMode==='legacy')void refreshAnalysisCatalog();
    else if(resultsTab==='records'&&recordMode==='runs')void refreshLogs({reset:true});
    else void evaluationResults.load(true);
  });for(const selector of ['#log-filter','#log-status-filter'])$(selector).addEventListener('change',()=>{checkedResults.clear();renderRunList();});
  $('#log-record-scope').addEventListener('change',()=>{checkedResults.clear();runs=[];resultsOffset=0;resultsHasMore=true;clearResult();renderRunList();refreshLogs({reset:true,force:true});});
  $('#load-more-results').addEventListener('click',loadMoreResults);
  $('#select-visible-results').addEventListener('change',event=>{for(const run of filteredResults())if(!resultIsActive(run)&&!run.deleted_at){if(event.target.checked)checkedResults.add(run.run_id);else checkedResults.delete(run.run_id);}renderRunList();});
  $('#delete-selected-results').addEventListener('click',openBatchResultDelete);
  $('#result-batch-delete-form').addEventListener('submit',deleteSelectedResults);
  $('#refresh-pricing').addEventListener('click',()=>refreshPricingStatus(true));
  $('#rename-result').addEventListener('click',openResultRename);
  $('#delete-result').addEventListener('click',openResultDelete);
  $('#restore-result').addEventListener('click',restoreResult);
  $('#result-name-form').addEventListener('submit',saveResultName);
  $('#result-auto-name').addEventListener('click',()=>{$('#result-name-input').value='';$('#result-name-input').focus();});
  $('#result-delete-form').addEventListener('submit',deleteResult);
  for(const action of ['name','delete','batch-delete']){const dialog=$(`#result-${action}-dialog`);$(`#cancel-result-${action}`).addEventListener('click',()=>dialog.close());dialog.addEventListener('cancel',event=>{if(resultMutationPending)event.preventDefault();});}
  for(const tab of ['records','analysis'])$(`#results-${tab}-tab`).addEventListener('click',()=>showResultsTab(tab));
  $('#results-batches-mode').addEventListener('click',()=>showRecordMode('batches'));
  $('#results-runs-mode').addEventListener('click',()=>showRecordMode('runs'));
  $('#results-compare-mode').addEventListener('click',()=>showAnalysisMode('compare'));
  $('#results-legacy-mode').addEventListener('click',()=>showAnalysisMode('legacy'));
  $('#results-analysis-form').addEventListener('submit',event=>{event.preventDefault();runAnalysis();});
  $('#result-children').addEventListener('click',event=>{const button=event.target.closest('[data-result-run]');if(button){showRun(runs.find(run=>run.run_id===button.dataset.resultRun)||{run_id:button.dataset.resultRun});document.dispatchEvent(new CustomEvent('tieract:navigate',{detail:{path:'logs/run/'+encodeURIComponent(button.dataset.resultRun)+'/overview'}}));}});
  try{
    const [,nextConfigs]=await Promise.all([reloadResearchCatalog(),request('policy/config')]);configs=nextConfigs;
    updatePolicyModelOptions(configs.lerobot?.catalog||configs.smolvla?.catalog||[]);
    updateSceneInfo();updateCompareCriterion();updatePolicySummary();
    if(catalog&&!$('#policy-task').value)setTaskDraft($('#policy-task'),catalog.tasks[$('#task-select').value]?.instruction||'');
  }catch(error){context.toast(error.message);}
}

async function startPolicy(oneChunk){
  try{const kind=$('#policy-kind').value;if(kind==='smolvla'&&policyRobot!=='so101')throw new Error('默认 SmolVLA 仅适配 SO-101；请切换机器人或配置匹配本体的 VLA / WAM。');if(kind==='lerobot'&&!['arx_x5','so101'].includes(policyRobot))throw new Error('本地 LeRobot 当前仅适配双 X5 与 SO-101。');const timingError=policyTimingError(configs[kind]?.dt_s);if(timingError)throw new Error(timingError);await request('policy/start',{kind,task:$('#policy-task').value.trim(),one_chunk:oneChunk,max_sim_time_s:Number($('#policy-time-limit').value),record_video:$('#policy-record-video').checked});}catch(error){context.toast(error.message);$('#policy-message').textContent=error.message;}
}

async function openPolicySettings(){
  try{
    configs=await request('policy/config');const kind=$('#policy-kind').value,c=configs[kind];
    updatePolicyModelOptions(c.catalog||[]);
    $('#policy-config-model').value=c.model;$('#policy-config-endpoint').value=c.endpoint;
    $('#policy-config-key').value='';$('#policy-config-key').placeholder=c.has_api_key?'当前接口已有密钥，留空保留':'可选，仅保存在服务内存';
    $('#policy-config-device').value=c.device;$('#policy-config-horizon').value=c.horizon;$('#policy-config-dt').value=c.dt_s;
    updatePolicyTimingField();
    $('#policy-config-chunks').value=c.max_chunks;$('#policy-config-timeout').value=c.timeout_s;
    const local=kind==='smolvla'||kind==='lerobot';
    $('#policy-endpoint-field').hidden=local;$('#policy-key-field').hidden=local;$('#policy-device-field').hidden=!local;
    $('#policy-config-help').textContent=kind==='smolvla'?'默认使用官方 lerobot/smolvla_base，也可填写匹配 SO-101 的微调权重。动作映射和限幅结果会保存在日志中。':kind==='lerobot'?'本地 LeRobot 侧车加载检查点（π0.5、π0、π0-FAST、SmolVLA、WALL-X 等）；RoboDojo 双 X5 使用 14 维动作块。':`填写实际运行 ${names[kind]} 的服务地址。接口接收三路图像、机械臂状态和任务，返回关节动作块或末端位姿；协议见项目 POLICY_PROTOCOL.md。`;
    if(policyControlTimestep){const label=policyControlEngine==='omnigibson'?'OmniGibson':'RoboDojo';$('#policy-config-help').textContent+=` 当前 ${label} 原生控制周期为 ${formatTimestep(policyControlTimestep)} 秒：动作间隔请选择其正整数倍；建议 ${policyTimingExamples(policyControlTimestep).split('、')[0]} 秒。策略服务返回的 dt_s 也须一致。现有配置不会自动修改。`;}
    $('#policy-config-error').hidden=true;$('#policy-config-dialog').showModal();
  }catch(error){context.toast(error.message);}
}
async function savePolicySettings(event){
  event.preventDefault();const kind=$('#policy-kind').value;
  try{
    const timingError=policyTimingError($('#policy-config-dt').value);if(timingError)throw new Error(timingError);
    const local=kind==='smolvla'||kind==='lerobot';
    configs[kind]=await request('policy/config',{kind,model:$('#policy-config-model').value.trim(),endpoint:local?'':$('#policy-config-endpoint').value.trim(),api_key:$('#policy-config-key').value,
      device:$('#policy-config-device').value,horizon:Number($('#policy-config-horizon').value),dt_s:Number($('#policy-config-dt').value),max_chunks:Number($('#policy-config-chunks').value),timeout_s:Number($('#policy-config-timeout').value)});
    updatePolicyModelOptions(configs[kind].catalog||[]);
    $('#policy-config-key').value='';$('#policy-config-dialog').close();updatePolicySummary();context.toast('策略配置已应用。');
  }catch(error){$('#policy-config-error').textContent=error.message;$('#policy-config-error').hidden=false;}
}

export function renderResearch(state){
  latestResearchState=state;
  if(!context)return;
  const matchingCatalog=!catalog?.engine_id||!state.backend?.engine_id||catalog.engine_id===state.backend.engine_id;
  if(catalog&&matchingCatalog&&catalog.scenes.some(scene=>scene.id===state.scene_id)&&state.generation!==lastGeneration){
    lastGeneration=state.generation;$('#scene-select').value=state.scene_id;$('#scene-seed').value=state.seed;
    tasksFor(state.scene_id,$('#task-select'),state.evaluation?.task_id);updateSceneInfo();
    $('#model-note').hidden=!state.model_note;$('#model-note').textContent=state.model_note;
  }
  const taskContext=JSON.stringify([state.session_id,state.backend?.engine_id,state.generation,state.evaluation?.task_id]);
  if(taskContext!==lastTaskContext&&state.evaluation?.instruction){lastTaskContext=taskContext;for(const id of ['#command','#policy-task'])syncTaskDraft($(id),state.evaluation.instruction);}
  renderSceneEvaluation(state.evaluation,state);
  if(state.model==='rm65_gaia'){$('#gripper-label').textContent='灵巧手';$('#gripper-status').textContent='15 关节';$('#gripper-detail').textContent='可在关节控制中逐指调节';}
  const policy=state.policy||{},comparison=state.comparison||{},locked=!!(state.ready===false||state.backend_switching||!matchingCatalog||context.catalogReady?.()===false||state.agent?.active||policy.active||comparison.active||state.research?.active||state.experiment?.active||(state.benchmark?.active||state.harnesspai?.active));
  policyRobot=state.model;researchControlsLocked=locked;environmentDiscrete=['text','discrete'].includes(state.backend?.action_mode);
  const nativeStepEngine=['robodojo','omnigibson'].includes(state.backend?.engine_id);
  policyControlEngine=nativeStepEngine?state.backend.engine_id:null;
  policyControlTimestep=nativeStepEngine&&Number.isFinite(state.timestep)&&state.timestep>0?state.timestep:null;
  updatePolicyTimingField();
  pairedStateSupported=!Array.isArray(state.backend?.capabilities)||['checkpoint','restore'].every(name=>state.backend.capabilities.includes(name));
  $('#policy-status').textContent=statuses[policy.status]||policy.status||'等待任务';$('#policy-message').textContent=policy.message||'';
  $('#policy-round').textContent=`${policy.round||0} / ${policy.max_rounds||configs[$('#policy-kind').value]?.max_chunks||60} 次`;
  renderRunTimer($('#policy-run-time'),policy);renderRunTimer($('#comparison-run-time'),comparison);
  const policyConfigEditable=policy.status==='repair_paused'&&!state.agent?.active&&!comparison.active&&!state.research?.active&&!state.experiment?.active&&!(state.benchmark?.active||state.harnesspai?.active);
  $('#policy-stop').disabled=!policy.active;$('#policy-start').disabled=locked;$('#policy-one-chunk').disabled=locked;$('#policy-settings').disabled=(policy.active&&!policyConfigEditable)||comparison.active||state.research?.active||state.experiment?.active||(state.benchmark?.active||state.harnesspai?.active);$('#policy-kind').disabled=locked;
  $('#policy-record-video').disabled=locked;$('#compare-record-video').disabled=locked;renderRunVideo($('#policy-video'),policy.run_id,policy.video,policy.video_views);
  for(const selector of ['#apply-scene','#scene-select','#task-select','#scene-seed'])$(selector).disabled=locked||$('#reset').disabled;
  document.querySelectorAll('#task-library-filter button').forEach(button=>button.disabled=locked||$('#reset').disabled);
  if(sceneInstanceRange()?.count===0){$('#apply-scene').disabled=true;$('#scene-seed').disabled=true;}
  if(selectedTaskBlock())$('#apply-scene').disabled=true;
  $('#compare-start').disabled=locked;$('#compare-stop').disabled=!comparison.active;
  document.querySelectorAll('#comparison-form input,#comparison-form select').forEach(input=>input.disabled=comparison.active);
  updatePolicyAvailability(state.model,locked);updateComparisonAvailability(locked);
  $('#policy-log-link').hidden=!policy.run_id;if(policy.run_id)$('#policy-log-link').href=`/api/runs/${policy.run_id}/download`;
  renderRoundTimeline($('#policy-history'),policy);
  $('#comparison-message').textContent=comparison.message==='选择同一任务下要比较的方法。'?'待运行':comparison.message||'待运行';
  const rowsKey=JSON.stringify(comparison.rows||[]);
  if(rowsKey!==lastRows){lastRows=rowsKey;renderComparison(comparison.rows||[]);}
  const keys=['agent','policy','comparison','research','experiment','benchmark','harnesspai'],runStates=JSON.stringify(keys.map(key=>[state[key]?.run_id,state[key]?.status,state[key]?.active]));
  if(currentPage==='logs'&&resultsTab==='records'&&recordMode==='runs'&&!refreshingResults&&Date.now()-lastResultRefresh>3000&&(runStates!==lastRunStates||keys.some(key=>state[key]?.active))){lastRunStates=runStates;refreshLogs();}
  if(currentPage==='logs'&&resultsTab==='records'&&recordMode==='runs'&&Date.now()-lastPricingCheck>(pricingState?.refreshing?3000:60000))refreshPricingStatus();
}

function renderComparison(rows){
  const root=$('#comparison-rows');
  if(!rows.length){root.innerHTML='<tr><td colspan="8" class="empty-state">暂无对比结果</td></tr>';$('#comparison-cards').replaceChildren();return;}
  const seconds=value=>value==null?'—':Number(value).toFixed(2)+' s';
  root.innerHTML=rows.map(row=>{const m=row.metrics||{},valid=!!row.metrics&&!['error','stopped'].includes(row.status);return `<tr><td><strong>${escape(names[row.method])}</strong><small>种子 ${row.seed}</small></td><td><code>${escape(row.initial_state_id)}</code></td><td title="${escape(row.message)}">${escape(statuses[row.status]||row.status)}</td><td>${valid?(m.success===true?'<span class="result-pill success">成功</span>':'<span class="result-pill">未达成</span>'):'—'}</td><td>${seconds(m.sim_time_s)}</td><td>${seconds(m.mean_inference_s)}</td><td>${m.inference_count??'—'}</td><td>${row.run_id?`<a href="/api/runs/${escape(row.run_id)}/download">JSONL ↗</a>${runVideoMarkup(row.run_id,row.video,true)}`:'—'}</td></tr>`;}).join('');
  const methods=[...new Set(rows.map(row=>row.method))];
  const cards=$('#comparison-cards');
  cards.innerHTML=methods.map((method,idx)=>{
    const group=rows.filter(row=>row.method===method),last=group.at(-1),success=group.filter(row=>row.metrics?.success===true&&!['error','stopped'].includes(row.status)).length;
    return `<article class="panel comparison-card"><div class="comparison-card-heading"><strong>${escape(names[method])}</strong><span>${escape(statuses[last.status]||last.status)}</span></div>${last.run_id?`<img src="/api/runs/${escape(last.run_id)}/frame" alt="${escape(names[method])} 运行最终画面">`:'<div class="comparison-placeholder">正在运行，结束后显示真实画面</div>'}<div class="comparison-card-metrics"><div><small>成功 / 全部分配试验</small><strong>${success} / ${group.length}</strong></div><div><small>错误 / 停止</small><strong>${group.filter(row=>row.status==='error').length} / ${group.filter(row=>row.status==='stopped').length}</strong></div></div><p>${escape(last.message||'等待执行结果。')}</p><div class="comparison-card-video" data-comparison-video="${idx}" hidden></div></article>`;
  }).join('');
  methods.forEach((method,idx)=>{
    const last=rows.filter(row=>row.method===method).at(-1);
    const slot=cards.querySelector(`[data-comparison-video="${idx}"]`);
    if(slot&&last?.run_id)renderRunVideo(slot,last.run_id,last.video,last.video_views);
  });
}

function resultError(error){$('#results-error').textContent=error.message;$('#results-error').hidden=false;context.toast(error.message);}
export function category(run){if(run.active||['unfinished','interrupted','running','preparing','observing','thinking','executing','loading','planning','deciding','verifying','replan'].includes(run.status))return 'unfinished';if(['stopped','cancelled','canceled'].includes(run.status))return 'stopped';if((run.metrics?.success===true||run.evaluation?.success===true)&&!['error','failed'].includes(run.status))return 'success';return 'error';}
function resultModel(run){return run.model||run.config?.model||run.recipe?.agent?.model||run.recipe?.policy?.model||'';}
function resultName(run){return recordDisplayName(run);}
function resultIsActive(run){return !!run.active||run.status==='running';}
function resultScope(){return $('#log-record-scope').value==='deleted';}
function resultListPath(offset){return `runs?limit=${RESULTS_PAGE_SIZE}&offset=${offset}&deleted=${resultScope()}`;}
function filteredResults(){return runs.filter(run=>($('#log-filter').value==='all'||run.kind===$('#log-filter').value)&&($('#log-status-filter').value==='all'||category(run)===$('#log-status-filter').value));}
function runKinds(kind,run=null){
  if(kind==='benchmark'){
    const bid=run?.benchmark?.benchmark_id||run?.benchmark_id||'';
    if(bid==='behavior'||bid==='behavior_1k')return 'BEHAVIOR-1K 基准评测';
    if(bid==='libero'||bid==='libero_agent')return 'LIBERO 基准评测';
    if(bid==='robodojo')return 'RoboDojo 基准评测';
    return '官方基准评测';
  }
  return {agent:'视觉 Agent',policy:'策略模型',composition:'方法版本运行',subtask_router:'子任务路由',comparison:'对比实验',research_experiment:'RSI 配对评测',repair:'故障修复 Agent',harnesspai:'HarnessPAI 程序验证'}[kind]||kind;
}
function fillSelect(select,items,placeholder){const previous=select.value;select.replaceChildren();const first=document.createElement('option');first.value='';first.textContent=placeholder;select.append(first);for(const value of [...new Set(items.filter(Boolean))].sort()){const option=document.createElement('option');option.value=value;option.textContent=value;select.append(option);}if([...select.options].some(option=>option.value===previous))select.value=previous;}
function mergeRunPages(...pages){const records=new Map();for(const page of pages)for(const run of page)if(!records.has(run.run_id))records.set(run.run_id,run);return [...records.values()].sort((a,b)=>a.run_id===b.run_id?0:a.run_id>b.run_id?-1:1);}
function resultPagingState(){const button=$('#load-more-results');button.disabled=refreshingResults||!resultsHasMore;button.textContent=refreshingResults?'正在读取结果…':resultsHasMore?'加载更多结果':'已读取全部结果';}
async function refreshLogs({reset=false,force=false}={}){
  if(refreshingResults&&!force)return;const generation=++resultsGeneration;refreshingResults=true;lastResultRefresh=Date.now();$('#results-error').hidden=true;
  resultPagingState();
  try{
    const page=await request(resultListPath(0));if(generation!==resultsGeneration)return;const known=new Set(runs.map(run=>run.run_id));
    if(reset||!runs.length||page.length<RESULTS_PAGE_SIZE||!page.some(run=>known.has(run.run_id))){runs=page;resultsOffset=page.length;resultsHasMore=page.length===RESULTS_PAGE_SIZE;}
    else{resultsOffset+=page.filter(run=>!known.has(run.run_id)).length;runs=mergeRunPages(page,runs);}
    renderRunList();const chosen=runs.find(run=>run.run_id===selectedRun);if(chosen)await showRun(chosen);else if(!selectedRun&&runs.length)await showRun(runs[0]);else if(selectedRun&&reset)await showRun(selectedResult||{run_id:selectedRun});else if(!runs.length)clearResult();
  }catch(error){if(generation===resultsGeneration)resultError(error);}finally{if(generation===resultsGeneration){refreshingResults=false;resultPagingState();}}
}
async function loadMoreResults(){
  if(refreshingResults||!resultsHasMore)return;const generation=++resultsGeneration;refreshingResults=true;lastResultRefresh=Date.now();$('#results-error').hidden=true;resultPagingState();
  try{const page=await request(resultListPath(resultsOffset));if(generation!==resultsGeneration)return;resultsOffset+=page.length;resultsHasMore=page.length===RESULTS_PAGE_SIZE;runs=mergeRunPages(runs,page);renderRunList();}
  catch(error){if(generation===resultsGeneration)resultError(error);}finally{if(generation===resultsGeneration){refreshingResults=false;resultPagingState();}}
}
function renderRunList(){
  const filtered=filteredResults(),eligible=new Set(filtered.filter(run=>!resultIsActive(run)&&!run.deleted_at).map(run=>run.run_id));
  for(const id of checkedResults)if(!eligible.has(id))checkedResults.delete(id);
  renderBatchControls();
  $('#results-count').textContent=`显示 ${filtered.length} / 已读取 ${runs.length} 条${resultScope()?'已删除记录，可恢复。':'运行，包含错误与取消。'}`;
  const root=$('#run-list');root.replaceChildren();if(!filtered.length){root.innerHTML='<p class="empty-state">筛选条件下没有运行记录。</p>';return;}
  for(const run of filtered){const row=document.createElement('div');row.className='run-select-row';if(!resultScope()){const choice=document.createElement('label');choice.className='run-select-control';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.checked=checkedResults.has(run.run_id);checkbox.disabled=resultIsActive(run)||resultMutationPending;checkbox.setAttribute('aria-label',`选择实验 ${resultName(run)}`);choice.title=resultIsActive(run)?'实验正在运行，结束后可选择删除。':'选择这条实验记录';checkbox.addEventListener('change',()=>{if(checkbox.checked)checkedResults.add(run.run_id);else checkedResults.delete(run.run_id);renderBatchControls();});choice.append(checkbox);row.append(choice);}const button=document.createElement('button');button.className='run-list-item'+(selectedRun===run.run_id?' selected':'');const wall=metric(run.elapsed_s)??metric(run.metrics?.wall_time_s)??metric(run.wall_time_s);button.innerHTML=`<span>${escape(runKinds(run.kind,run))}<em>${escape(statuses[run.status]||run.status)}</em></span><strong>${escape(resultName(run))}</strong><p class="run-task-summary" title="${escape(run.task||'未记录任务指令')}">${escape(run.task||'未记录任务指令')}</p><small>墙钟 ${secondsText(wall)}</small>`;button.addEventListener('click',()=>{showRun(run);document.dispatchEvent(new CustomEvent('tieract:navigate',{detail:{path:'logs/run/'+encodeURIComponent(run.run_id)+'/overview'}}));});row.append(button);root.append(row);}
}
function renderBatchControls(){
  const eligible=filteredResults().filter(run=>!resultIsActive(run)&&!run.deleted_at),chosen=eligible.filter(run=>checkedResults.has(run.run_id)).length;
  $('#result-batch-controls').hidden=resultScope();const select=$('#select-visible-results');select.checked=eligible.length>0&&chosen===eligible.length;select.indeterminate=chosen>0&&chosen<eligible.length;select.disabled=resultMutationPending||!eligible.length;
  $('#selected-results-count').textContent=`已选择 ${checkedResults.size} 条${checkedResults.size>1000?'，每批最多 1000 条，请减少选择。':'；全选仅覆盖已显示的可删除记录。'}`;$('#delete-selected-results').disabled=resultMutationPending||!checkedResults.size||checkedResults.size>1000;
}
async function showRun(run){
  const id=run.run_id;if(selectedRun!==id)clearResult();const generation=++detailGeneration;selectedRun=id;selectedResult=run;renderRunList();$('#results-error').hidden=true;renderResultActions(run);
  try{const [analysis,events]=await Promise.all([request(`runs/${encodeURIComponent(id)}/analysis`),request(`runs/${encodeURIComponent(id)}/events`)]);if(selectedRun!==id||generation!==detailGeneration)return;
    const video=await selectRunVideo(run,analysis,async()=>{
      const response=await fetch(`/api/runs/${encodeURIComponent(id)}/artifact/summary.json`,{signal:AbortSignal.timeout(5000)});
      if(response.ok)return (await response.json()).artifacts;
    });
    if(selectedRun!==id||generation!==detailGeneration)return;
    selectedResult={...run,...analysis};renderResultActions(selectedResult);
    renderEventJournal($('#log-detail'),events,id);
    const verificationEvents=Array.isArray(analysis.completion_verifications)?null:events.filter(event=>event.event==='completion_verification');
    const detailKey=JSON.stringify([id,analysis,verificationEvents,video]);if(detailKey===lastDetailKey)return;
    $('#log-download').hidden=false;$('#log-download').href=`/api/runs/${encodeURIComponent(id)}/download`;
    renderRunVideo($('#log-video'),id,video);renderResultAnalysis(analysis,run,events);lastDetailKey=detailKey;
  }catch(error){if(selectedRun===id&&generation===detailGeneration)resultError(error);}
}
function clearResult(){
  const program=$('#result-harnesspai');if(program){program.replaceChildren();program.hidden=true;}
  const benchmark=$('#result-native-benchmark');if(benchmark){benchmark.replaceChildren();benchmark.hidden=true;}
  selectedRun='';selectedResult=null;lastDetailKey='';detailGeneration++;$('#log-detail-title').textContent='选择一条实验结果';$('#log-detail-id').textContent='';$('#log-download').hidden=true;$('#result-actions').hidden=true;$('#result-management-note').hidden=true;
  for(const selector of ['#result-summary','#result-calls','#result-children','#result-task-text'])$(selector).replaceChildren();
  for(const selector of ['#result-experiment-costs','#result-round-timeline','#result-round-charts','#result-chart-note','#result-outcome-message','#result-data-issues','#result-cost-panel','#result-evaluation'])$(selector).hidden=true;
  renderRunVideo($('#log-video'),'',null);$('#result-description').replaceChildren();renderEventJournal($('#log-detail'),[],'');
}
function renderResultActions(run){
  $('#log-detail-title').textContent=resultName(run);$('#log-detail-id').textContent=run.run_id;$('#result-actions').hidden=false;
  $('#rename-result').disabled=resultMutationPending;$('#delete-result').hidden=!!run.deleted_at;$('#delete-result').disabled=resultIsActive(run)||resultMutationPending;$('#restore-result').hidden=!run.deleted_at;$('#restore-result').disabled=resultMutationPending;
  const note=run.deleted_at?`已于 ${run.deleted_at} 移入回收站，已从跨实验分析中移除。原始日志和轨迹视频保留，可恢复。`:resultIsActive(run)?'实验正在运行，结束后可删除记录。':'';
  $('#result-management-note').textContent=note;$('#result-management-note').hidden=!note;
}
function openResultRename(){
  if(!selectedResult||resultMutationPending)return;const dialog=$('#result-name-dialog');dialog.dataset.runId=selectedResult.run_id;$('#result-name-input').value=selectedResult.custom_name||'';$('#result-name-input').placeholder=recordDisplayName({default_name:selectedResult.default_name,run_id:selectedResult.run_id});$('#result-name-default').textContent=`自动名称：${recordDisplayName({default_name:selectedResult.default_name,run_id:selectedResult.run_id})}`;$('#result-name-error').textContent='';dialog.showModal();$('#result-name-input').focus();
}
function openResultDelete(){
  if(!selectedResult||resultIsActive(selectedResult)||resultMutationPending)return;const dialog=$('#result-delete-dialog');dialog.dataset.runId=selectedResult.run_id;$('#result-delete-name').textContent=resultName(selectedResult);$('#result-delete-id').textContent=selectedResult.run_id;$('#result-delete-error').textContent='';dialog.showModal();
}
function setResultMutationPending(pending){
  resultMutationPending=pending;for(const selector of ['#result-name-input','#save-result-name','#result-auto-name','#cancel-result-name','#confirm-result-delete','#cancel-result-delete','#confirm-result-batch-delete','#cancel-result-batch-delete'])$(selector).disabled=pending;
  renderRunList();
  if(selectedResult)renderResultActions(selectedResult);
}
async function refreshManagedResults(){
  analysisGeneration++;
  await refreshLogs({reset:true,force:true});await refreshAnalysisCatalog();
  if(hasAnalysisResults){if($('#analysis-model').value&&$('#analysis-task').value)await runAnalysis();else clearAnalysis('实验记录已更新，请重新选择模型与任务。');}
}
async function saveResultName(event){
  event.preventDefault();if(resultMutationPending)return;const dialog=$('#result-name-dialog'),id=dialog.dataset.runId;setResultMutationPending(true);$('#result-name-error').textContent='';
  try{await request(`runs/${encodeURIComponent(id)}`,{name:$('#result-name-input').value},'PATCH');dialog.close();await refreshManagedResults();context.toast('实验名称已保存。');}
  catch(error){$('#result-name-error').textContent=error.message;resultError(error);}finally{setResultMutationPending(false);}
}
async function deleteResult(event){
  event.preventDefault();if(resultMutationPending)return;const dialog=$('#result-delete-dialog'),id=dialog.dataset.runId;setResultMutationPending(true);$('#result-delete-error').textContent='';
  try{await request(`runs/${encodeURIComponent(id)}`,undefined,'DELETE');dialog.close();clearResult();await refreshManagedResults();context.toast('实验记录已移入回收站，可随时恢复。');}
  catch(error){$('#result-delete-error').textContent=error.message;resultError(error);}finally{setResultMutationPending(false);}
}
async function restoreResult(){
  if(!selectedResult||resultMutationPending)return;const id=selectedResult.run_id;setResultMutationPending(true);
  try{await request(`runs/${encodeURIComponent(id)}/restore`,{});clearResult();await refreshManagedResults();context.toast('实验记录已恢复，可在实验记录列表查看。');}
  catch(error){resultError(error);}finally{setResultMutationPending(false);}
}
function openBatchResultDelete(){
  if(resultMutationPending||resultScope()||!checkedResults.size||checkedResults.size>1000)return;
  batchDeleteIds=[...checkedResults];$('#result-batch-delete-count').textContent=`将所选 ${batchDeleteIds.length} 条实验记录移入回收站。`;$('#result-batch-delete-list').replaceChildren();
  for(const id of batchDeleteIds){const item=document.createElement('li');item.textContent=`${resultName(runs.find(run=>run.run_id===id)||{run_id:id})} / ${id}`;$('#result-batch-delete-list').append(item);}
  $('#result-batch-delete-error').textContent='';$('#result-batch-delete-dialog').showModal();
}
async function deleteSelectedResults(event){
  event.preventDefault();if(resultMutationPending||!batchDeleteIds.length)return;const ids=[...batchDeleteIds],namesById=new Map(runs.map(run=>[run.run_id,resultName(run)]));setResultMutationPending(true);$('#result-batch-delete-error').textContent='';
  try{const response=await request('runs/batch-delete',{run_ids:ids}),deleted=response.deleted||[],failed=response.failed||[];$('#result-batch-delete-dialog').close();
    for(const id of deleted)checkedResults.delete(id);if(deleted.includes(selectedRun))clearResult();await refreshManagedResults();
    const message=`已移入回收站 ${deleted.length} 条${failed.length?`，未删除 ${failed.length} 条。`:'。'}`;$('#results-batch-outcome').hidden=false;$('#results-batch-outcome-summary').textContent=message;$('#results-batch-failures').replaceChildren();
    for(const failure of failed){const item=document.createElement('li');item.textContent=`${namesById.get(failure.run_id)||failure.run_id}（${failure.run_id}）：${failure.detail}`;$('#results-batch-failures').append(item);}
    context.toast(failed.length?`${message}具体原因见结果列表上方。`:message);
  }catch(error){$('#result-batch-delete-error').textContent=error.message;resultError(error);}finally{setResultMutationPending(false);}
}
function moneyText(value){
  const amount=metric(value);if(amount==null)return '不可估算';
  return amount>0&&amount<1e-8?`USD ${amount.toExponential(3)}`:`USD ${amount.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:8})}`;
}
function moneyMarkup(value){return metric(value)==null?'不可估算':`<span data-currency-amount="${value}">${escape(moneyText(value))}</span>`;}
function localPriceTime(value){if(!value)return '未记录';const date=new Date(value);return Number.isNaN(date.getTime())?String(value):date.toLocaleString('zh-CN',{hour12:false});}
function priceSourceLink(url,label='官方价格页 ↗'){
  if(typeof url!=='string'||!/^https?:\/\//i.test(url))return '<span>未提供来源链接</span>';
  return `<a class="text-button" href="${escape(url)}" target="_blank" rel="noopener noreferrer">${escape(label)}</a>`;
}
function costAmountMarkup(cost){
  const hasReference=!!cost?.has_reference||cost?.status==='reference'||metric(cost?.reference_amount_usd)!=null;
  function amountText(prefix=''){
    const amount=metric(cost?.[prefix+'amount_usd']),known=metric(cost?.['known_'+prefix+'amount_usd']),minimum=metric(cost?.[prefix+'amount_min_usd']),maximum=metric(cost?.[prefix+'amount_max_usd']);
    return amount!=null?moneyMarkup(amount):minimum!=null&&maximum!=null?`${moneyMarkup(minimum)} ～ ${moneyMarkup(maximum)}`:known>0?`${moneyMarkup(known)}（已知部分）`:'暂无可估算用量或单价';
  }
  const showApi=!hasReference||cost?.billable_calls>0||cost?.local_calls>0;
  return `${showApi?`<div><small>API 费用估算</small><strong>${amountText()}</strong></div>`:''}${hasReference?`<div class="cost-reference"><small>Codex 订阅 / API 等价参考</small><strong>${amountText('reference_')}</strong><span>按官网 API 单价计算，用于对照用量成本，不代表订阅实际扣费。</span></div>`:''}`;
}
function costBreakdownMarkup(rows){
  if(!rows?.length)return '<p class="research-note">没有可展示的计价组成。</p>';
  const components={input:'输入',input_tokens:'输入',uncached_input:'未缓存输入',input_uncached:'未缓存输入',cached_input:'缓存命中输入',input_cached:'缓存命中输入',cache_read:'缓存读取',cache_creation:'缓存写入',cache_write:'缓存写入',output:'输出',output_tokens:'输出',reasoning:'推理'};
  return `<div class="result-table-wrap"><table class="result-table cost-breakdown-table" role="table"><thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">组成</th><th scope="col" role="columnheader">Tokens</th><th scope="col" role="columnheader">USD / 百万 tokens</th><th scope="col" role="columnheader">估算金额 / USD</th></tr></thead><tbody role="rowgroup">${rows.map(row=>`<tr role="row"><td role="cell"><span class="cost-cell-label" aria-hidden="true">组成</span>${escape(components[row.component]||row.component||'未记录')}</td><td role="cell"><span class="cost-cell-label" aria-hidden="true">Tokens</span>${numberText(row.tokens)}</td><td role="cell"><span class="cost-cell-label" aria-hidden="true">USD / 百万 tokens</span>${escape(metric(row.rate_per_million)==null?'未记录':String(row.rate_per_million))}</td><td role="cell"><span class="cost-cell-label" aria-hidden="true">估算金额 / USD</span>${escape(moneyText(row.amount_usd))}</td></tr>`).join('')}</tbody></table></div>`;
}
function costDiagnosisText(cost){
  if((metric(cost?.amount_min_usd)!=null&&metric(cost?.amount_max_usd)!=null)||(metric(cost?.reference_amount_min_usd)!=null&&metric(cost?.reference_amount_max_usd)!=null))return '金额上下界来自尚未确定的计价条件，例如未覆盖年份的节假日日历；这不代表接口的 Token 用量一定缺失。';
  if(cost?.status==='partial'||cost?.status==='unavailable')return '费用未完整估算的具体原因见下方：可能缺少接口实际用量、缓存明细或适用单价。取消前未返回的 usage 不会按 0 补算。';
  if(cost?.calendar_sources?.length)return '已按有来源、限定年份的国务院全国放假安排核对峰谷条件；周末即使调休上班，也不作为周一至周五的高峰时段。';
  return '';
}
function renderResultCost(cost){
  $('#result-cost-panel').hidden=false;const state={complete:'全部调用已估算',partial:'费用范围或部分估算',unavailable:'费用不可估算',reference:'API 等价参考'}[cost?.status]||'费用未记录';
  $('#result-cost-amounts').innerHTML=costAmountMarkup(cost);
  const basis={recorded_snapshot:'按每次调用保存的价格快照计算。',current_price_estimate:'历史记录未保存价格快照，按当前可用价格估算；不代表实验当时的价格。',mixed:'包含已保存的价格快照与按当前价格补算的历史调用。'}[cost?.basis]||'尚无可用计价依据。';
  const types=[['billable_calls','API 调用'],['reference_calls','订阅参考调用'],['local_calls','本地策略调用']].filter(([key])=>metric(cost?.[key])!=null).map(([key,label])=>`${label} ${numberText(cost[key])} 次`).join(' / ');
  const calls=cost?.call_count_incomplete?`已估算 ${numberText(cost?.priced_calls)} 次 / 调用总数不完整（已知至少 ${numberText(cost?.total_calls)} 次） / 存在无法读取的调用记录`:`已确定单价与完整用量 ${numberText(cost?.priced_calls)} / ${numberText(cost?.total_calls)} 次调用${metric(cost?.missing_calls)==null?'':` / 尚未完整估算 ${numberText(cost.missing_calls)} 次`}`;
  $('#result-cost-note').textContent=`${state} / ${calls}。${basis}${costDiagnosisText(cost)}`;
  $('#result-cost-warnings').replaceChildren();for(const warning of cost?.warnings||[]){const item=document.createElement('li');item.textContent=warning;$('#result-cost-warnings').append(item);}$('#result-cost-warnings').hidden=!cost?.warnings?.length;
  $('#result-cost-breakdown').innerHTML=costBreakdownMarkup(cost?.breakdown);
  $('#result-price-snapshots').innerHTML=cost?.price_sources?.length?cost.price_sources.map(source=>`<p class="research-note">${escape(source.provider||'接口未记录')} / ${escape(source.model||'模型未记录')} / 价格更新时间（本地）${escape(localPriceTime(source.updated_at))} / ${priceSourceLink(source.source_url)}</p>`).join(''):'<p class="research-note">本实验没有可追溯的价格来源记录。</p>';
  $('#result-price-snapshots').insertAdjacentHTML('afterbegin',`<p class="research-note cost-provenance">${types?`${escape(types)}。`:''}费用按官方标价与接口返回用量估算，实际账单以服务商为准。</p>`);
  if(cost?.calendar_sources?.length)$('#result-price-snapshots').insertAdjacentHTML('beforeend',cost.calendar_sources.map(source=>`<p class="research-note">节假日日历适用 ${escape(source.coverage||source.year)} 年 / 官方文件日期 ${escape(source.document_date)} / ${priceSourceLink(source.source_url,'国务院年度放假安排依据 ↗')}</p>`).join(''));
  renderPricingStatus();
}
function callCostMarkup(cost){
  if(!cost)return '<div class="call-cost call-cost-missing">费用未记录</div>';
  const status={complete:'费用估算',partial:'费用范围或部分估算',unavailable:'费用不可估算',reference:'API 等价参考'}[cost.status]||'费用估算';
  const pricing=cost.pricing||{},basis={recorded_snapshot:'调用时价格快照',current_price_estimate:'按当前可用价格补算',mixed:'快照与当前价格混合'}[cost.basis]||'';
  return `<section class="call-cost"><div class="call-cost-summary"><span class="call-cost-state">${escape(status)}</span><div class="cost-amounts">${costAmountMarkup(cost)}</div></div><details class="call-disclosure" data-call-section="pricing"><summary>计费依据${cost.warnings?.length?`<span class="call-notice-count">${cost.warnings.length} 项说明</span>`:''}</summary><div class="call-pricing-body">${basis?`<p>${escape(basis)}</p>`:''}${pricing.updated_at?`<p>价格更新于 ${escape(localPriceTime(pricing.updated_at))}</p>`:''}${costDiagnosisText(cost)?`<p>${escape(costDiagnosisText(cost))}</p>`:''}<div class="call-source-links">${pricing.source_url?priceSourceLink(pricing.source_url):''}${cost.calendar_resolution?.source_url?priceSourceLink(cost.calendar_resolution.source_url,'节假日判定依据 ↗'):''}</div>${cost.warnings?.length?`<ul>${cost.warnings.map(warning=>`<li>${escape(warning)}</li>`).join('')}</ul>`:''}</div></details></section>`;
}
export function resultCallMarkup(row,analysis={}){
  const phase={agent:'视觉 Agent 调用',agent_inference:'视觉 Agent 调用',policy:'策略模型调用',policy_inference:'策略模型调用',planning:'主 Agent 规划',decision:'决策器调用',legacy_provider_output:'历史接口输出'}[row.phase]||row.phase||'模型调用';
  const state={complete:'调用完成',returned:'已返回',running:'调用中',cancelled:'已取消',error:'调用失败',interrupted:'服务中断'}[row.status]||row.status||'状态未记录';
  const tone=['complete','returned'].includes(row.status)?'success':['error','interrupted'].includes(row.status)?'error':row.status==='running'?'active':'neutral';
  const label=row.usage_scope==='harness_session'?'Harness 会话汇总':row.harness_mode==='autonomous'||row.round===0?'会话模型请求':row.round!=null?`第 ${row.round} 轮`:'模型请求';
  const provider={compatible:'兼容接口',codex:'Codex 登录',openai:'OpenAI',anthropic:'Anthropic',local:'本地模型'}[row.provider]||row.provider||'接口未记录';
  const effort=row.reasoning_effort||analysis.reasoning;
  const reasoning={provider_default:'服务默认',not_requested:'服务默认',low:'低',medium:'中',high:'高',xhigh:'更高',none:'关闭'}[effort]||effort||'服务默认';
  const outputState=callOutputState(row,{ended:row.status!=='running'});
  const publicText=outputState.text,reasoningText=outputState.reasoning;
  const download=analysis.run_id?`/api/runs/${encodeURIComponent(analysis.run_id)}/download`:'';
  const output=(name,title,text)=>`<details class="call-disclosure call-output" data-call-section="${name}"><summary>${title}</summary>${name==='tools'?toolEvidenceMarkup(text,download):evidenceMarkup(text,{download,prose:true})}</details>`;
  const missing=[!publicText?'公开输出':null,!reasoningText?'推理摘要':null].filter(Boolean);
  return `<summary class="call-card-heading"><span class="call-card-identity"><strong>${escape(row.model||'模型未记录')}</strong><small>${escape(label)} · ${escape(phase)}</small></span><span class="call-card-status" data-tone="${tone}">${escape(state)}</span><span class="call-card-duration">${metric(row.inference_s)==null?'未返回':secondsText(row.inference_s)}</span><span class="call-card-chevron" aria-hidden="true"></span></summary><div class="call-card-body"><div class="call-meta"><span>${escape(provider)}</span><span>推理强度 · ${escape(reasoning)}</span></div><dl class="call-usage-metrics">${[['输入',row.input_tokens],['输出',row.output_tokens],['推理',row.reasoning_tokens]].map(([title,value])=>`<div><dt>${title} Token</dt><dd>${numberText(value)}</dd></div>`).join('')}</dl>${row.usage_scope==='harness_session'?'<p class="call-scope-note">用量为完整会话汇总；模型耗时仅使用单独上报的 API 计时，缺失时保留未知。</p>':''}${row.error?`<p class="call-error">${escape(evidenceMessage(row.error))}</p>`:''}${publicText?output('output','模型输出',publicText):''}${reasoningText?output('reasoning','推理摘要',reasoningText):''}${outputState.tools.length?output("tools","模型发起的工具请求",outputState.tools):""}${missing.length?`<p class="call-empty-output">${outputState.legacy?"这条历史请求未保存公开输出和推理摘要。":outputState.limited?"本次响应未能完整保存公开文本。":outputState.tools.length&&!publicText?"本次模型返回了工具请求，没有附加文字。":`${row.status==='running'?'尚未返回':'未返回'}${missing.join('、')}`}</p>`:''}${callCostMarkup(row.cost)}</div>`;
}
function renderPricingStatus(){
  const busy=pricingRefreshing||pricingState?.refreshing;$('#refresh-pricing').disabled=!!busy;$('#refresh-pricing').textContent=busy?'正在更新官方价格…':'刷新官方价格';
  const interval=metric(pricingState?.refresh_interval_s),schedule=interval==null?'价格更新周期由服务端管理':`服务端每 ${numberText(interval/60)} 分钟自动更新`;
  $('#pricing-status').textContent=pricingLoading&&!pricingState?'正在读取价格来源状态…':`${schedule} / 最近价格更新（本地）${localPriceTime(pricingState?.updated_at)}${busy?' / 更新中':''}`;
  $('#pricing-error').textContent=pricingError;$('#pricing-error').hidden=!pricingError;
  $('#pricing-providers').innerHTML=pricingState?.providers?.length?pricingState.providers.map(source=>`<article class="pricing-provider"><div><strong>${escape(({openai:'OpenAI',anthropic:'Anthropic',deepseek:'DeepSeek',qwen:'Qwen / DashScope'})[source.provider]||source.provider)}</strong><span class="result-pill${source.status==='ready'?' success':''}">${escape({ready:'价格可用',stale:'保留上次价格',unavailable:'价格不可用'}[source.status]||source.status)}</span></div><p>${priceSourceLink(source.source_url)} / ${numberText(source.model_count)} 个模型</p><p>价格更新（本地）${escape(localPriceTime(source.updated_at))}<br>最近尝试（本地）${escape(localPriceTime(source.last_attempt_at))}</p>${source.error?`<p class="pricing-source-error">${escape(source.error)}</p>`:''}</article>`).join(''):'<p class="research-note">尚未取得官方价格来源状态。无法匹配的模型或用量会保留为费用缺失。</p>';
}
async function refreshPricingStatus(manual=false){
  if(pricingRefreshing||(!manual&&pricingLoading))return;const generation=++pricingGeneration;lastPricingCheck=Date.now();if(manual){pricingRefreshing=true;pricingError='';pricingErrorIsManual=false;}else pricingLoading=true;renderPricingStatus();
  try{const data=await request(manual?'pricing/refresh':'pricing',manual?{}:undefined);if(generation!==pricingGeneration)return;pricingState=data;if(manual||!pricingErrorIsManual)pricingError='';renderPricingStatus();
    if(manual){if(selectedResult)await showRun(selectedResult);const incomplete=data.providers?.some(source=>source.status!=='ready');context.toast(incomplete?'价格刷新结束，部分来源保留旧价格或暂不可用，详见来源状态。':'官方价格已刷新，当前实验费用已重新读取。');}
  }catch(error){if(generation===pricingGeneration){if(manual||!pricingErrorIsManual){pricingError=`价格状态更新失败：${error.message}${pricingState?'；仍显示上次取得的来源状态。':''}`;pricingErrorIsManual=manual;}if(manual)context.toast(pricingError);}}
  finally{if(generation===pricingGeneration){pricingLoading=false;pricingRefreshing=false;renderPricingStatus();}}
}
function tokenTotalText(total,field){
  if(metric(total[field])!=null)return numberText(total[field]);
  const known=metric(total['known_'+field]);
  return known>0?`${numberText(known)}（已知）`:'—';
}
// Render metadata as fields; raw experiment names, task text and logs stay intact.
export function appendResultMetadata(container, entries){
  for(const [label,value] of entries){
    const row=document.createElement('div'),term=document.createElement('dt'),description=document.createElement('dd');
    term.textContent=label;description.textContent=String(value??'未记录');row.append(term,description);container.append(row);
  }
}
function renderResultAnalysis(analysis,run,events=[]){
  const total=analysis.total||{},rounds=analysis.rounds||[],wall=metric(analysis.elapsed_s)??metric(run.metrics?.wall_time_s),state=statuses[analysis.status]||analysis.status;
  $('#result-description').replaceChildren();
  appendResultMetadata($('#result-description'),[
    ['方法',runKinds(analysis.kind||run.kind,analysis.benchmark?analysis:run)],['模型',analysis.model||resultModel(run)||'模型未记录'],
    ['推理强度',analysis.reasoning||'未记录'],['状态',state||'状态未记录'],
    ...(analysis.started_at?[['开始',analysis.started_at]]:[]),
    ...(analysis.recovery_assisted?[['恢复辅助',`${numberText(analysis.recovery_attempts)} 次；调用总量含诊断与重试`]]:[]),
  ]);
  $('#result-task-text').textContent=analysis.task||run.task||'';const message=analysis.message||analysis.error||run.message||'';$('#result-outcome-message').textContent=message?evidenceMessage(message):'';$('#result-outcome-message').hidden=!message;$('#result-outcome-message').classList.toggle('error',['error','failed','blocked'].includes(analysis.status||run.status));
  $('#result-data-issues').textContent=(analysis.issues||[]).length?`记录读取提示：${analysis.issues.map(evidenceMessage).slice(0,4).join('；')}${analysis.issues.length>4?` 等 ${analysis.issues.length} 项`:''}`:'';$('#result-data-issues').hidden=!analysis.issues?.length;
  const environmentSteps=metric((analysis.metrics??run.metrics)?.environment_steps);
  const simTimeVal=metric(analysis.robotics?.timing?.sim_time_s)??metric((analysis.metrics??run.metrics)?.sim_time_s);
  const usageLabel=total.calls===0&&total.input_tokens===0&&total.output_tokens===0?'无模型调用':total.usage_complete?'完整':'存在缺失';
  const roboticsData=analysis.robotics||(typeof computeRoboticsMetricsFallback==='function'?computeRoboticsMetricsFallback(analysis,run,events):null);
  const taskVerdict=roboticsData?.failure?.label||(typeof (analysis.metrics??run.metrics)?.success==='boolean'?((analysis.metrics??run.metrics).success?'验收通过':'未通过'):'待确认');
  $('#result-summary').innerHTML=[['任务结论',taskVerdict],[analysis.record_origin==='external_import'?'本次归档耗时':'完整墙钟',secondsText(wall)],...(simTimeVal==null?[]:[['仿真物理时长',secondsText(simTimeVal)]]),['模型调用次数',numberText(total.calls)],['总 tokens',tokenTotalText(total,'total_tokens')],['输出 tokens',tokenTotalText(total,'output_tokens')],[metric(total.inference_s)==null&&metric(total.known_inference_s)>0?'已知调用耗时':'累计调用耗时',metric(total.inference_s)!=null?secondsText(total.inference_s):metric(total.known_inference_s)>0?secondsText(total.known_inference_s)+'（不完整）':'未返回'],['用量记录',usageLabel],...(environmentSteps==null?[]:[['环境动作步数',numberText(environmentSteps)]])].map(([label,value])=>`<div><small>${escape(label)}</small><strong>${escape(value)}</strong></div>`).join('');
  renderResultCompletion(analysis,run,events);
  const roboticsPanel=$('#result-robotics-panel');
  if(roboticsPanel&&typeof renderSingleRunRobotics==='function'){
    const isBatch=['comparison','research_experiment'].includes(analysis.kind||run.kind);
    if(isBatch){roboticsPanel.hidden=true;roboticsPanel.replaceChildren();}
    else{
      renderSingleRunRobotics(roboticsPanel,roboticsData);
      if(!analysis.robotics?.trajectory_included&&analysis.run_id&&typeof fetch==='function'){
        const targetId=analysis.run_id,targetGen=detailGeneration;
        void fetch(`/api/runs/${encodeURIComponent(targetId)}/artifact/trajectory.jsonl`).then(r=>r.ok?r.text():null).then(trajText=>{
          if(!trajText||selectedRun!==targetId||detailGeneration!==targetGen)return;
          const enriched=computeRoboticsMetricsFallback(analysis,run,events,trajText);
          renderSingleRunRobotics(roboticsPanel,enriched);
        }).catch(()=>{});
      }
    }
  }
  if(analysis.harnesspai){
    const targetRun=analysis.run_id;
    void import('./harnesspai.js').then(mod=>{if(selectedRun===targetRun)mod.renderProgramAnalysis(analysis);}).catch(()=>{});
  }else{
    const program=$('#result-harnesspai');if(program){program.hidden=true;program.replaceChildren();}
  }
  renderNativeBenchmark(analysis);
  $('#result-round-timeline').hidden=false;
  renderResultCost(analysis.cost);
  renderExperimentCosts($('#result-experiment-costs'),analysis);
  renderRoundTimeline($('#result-round-timeline'),{run_id:analysis.run_id,status:analysis.status,active:analysis.status==='running'});
  applyResultRoundFocus();
  const callLabel=row=>row.usage_scope==='harness_session'?'Harness 会话汇总':row.harness_mode==='autonomous'||row.round===0?'会话模型请求':`第 ${row.round??'?'} 轮`;
  const points=rounds.map((row,index)=>({label:`${callLabel(row)} / 调用 ${row.call_id??index+1}`,shortLabel:`${index+1}`,value:row.output_tokens}));
  $('#result-round-charts').hidden=false;$('#result-chart-note').hidden=false;$('#result-token-chart').innerHTML=metricChartMarkup(points,'接口输出 tokens','模型调用 / 会话汇总');$('#result-time-chart').innerHTML=metricChartMarkup(points.map((point,index)=>({...point,value:rounds[index].inference_s})),'模型调用耗时','模型调用 / 会话汇总');
  const calls=$('#result-calls'),previous=new Map([...calls.querySelectorAll('details.result-call')].map(detail=>[detail.dataset.call,detail]));
  if(!rounds.length)$('#result-calls').innerHTML='<p class="empty-state">此运行没有模型调用记录。批量实验可打开下方子试验；接口调用前失败或取消也会保留整次运行。</p>';
  else calls.querySelector('.empty-state')?.remove();
  for(const [index,row] of rounds.entries()){
    const id=String(row.call_id??index),detail=previous.get(id)||document.createElement('details');previous.delete(id);detail.className='result-call';detail.dataset.call=id;
    const key=JSON.stringify([row,analysis.reasoning]),positions=new Map([...detail.querySelectorAll('pre')].map((pre,index)=>[pre.closest?.('[data-call-section]')?.dataset.callSection??index,{top:pre.scrollTop,left:pre.scrollLeft}]));
    if(detail._resultKey!==key){
    const expanded=new Set([...detail.querySelectorAll('details[open]')].map(node=>node.dataset.callSection));
    detail.innerHTML=resultCallMarkup(row,analysis);detail.querySelectorAll('details[data-call-section]').forEach(node=>{node.open=expanded.has(node.dataset.callSection);});detail._resultKey=key;
    }
    if(calls.children[index]!==detail)calls.insertBefore(detail,calls.children[index]||null);
    detail.querySelectorAll('pre').forEach((pre,index)=>{const position=positions.get(pre.closest?.('[data-call-section]')?.dataset.callSection??index);if(position){pre.scrollTop=position.top;pre.scrollLeft=position.left;}});
  }
  for(const detail of previous.values())detail.remove();
  appendResultMetadata($('#result-description'),analysisEnvironmentFields.map((field,index)=>[
    ['引擎','版本','评价来源','评价版本','机器人','场景','评价任务','Harness'][index],
    analysis[field]||analysis.backend?.[field]||'未记录',
  ]));
  $('#result-children').replaceChildren();if(analysis.children?.length){const label=document.createElement('p');label.className='research-note';label.textContent='本实验的子试验结果（包括未生成独立运行编号的失败或取消）：';$('#result-children').append(label);for(const child of analysis.children){const row=typeof child==='string'?{run_id:child}:child||{},entry=document.createElement('article');entry.className='result-child';const title=document.createElement('strong');title.textContent=[row.display_name||row.method_name||names[row.method]||row.method||row.task||'子试验',row.seed==null?'':`种子 ${row.seed}`,statuses[row.status||row.analysis_status]||row.status||row.analysis_status||'',row.deleted_at?'已移入回收站':''].filter(Boolean).join(' / ');entry.append(title);const messages=[row.message,row.error,row.analysis_error].filter(Boolean);if(messages.length){const reason=document.createElement('p');reason.textContent=messages.map(evidenceMessage).join('；');entry.append(reason);}if(row.run_id){const button=document.createElement('button');button.type='button';button.className='text-button';button.dataset.resultRun=row.run_id;button.textContent='查看子试验';entry.append(button);}else{const note=document.createElement('small');note.textContent='未生成独立运行编号，状态和错误由本批实验保留。';entry.append(note);}$('#result-children').append(entry);}}
}
function renderNativeBenchmark(analysis){
  let root=$('#result-native-benchmark');if(!root){root=document.createElement('section');root.id='result-native-benchmark';$('#result-summary').after(root);}
  root.replaceChildren();root.hidden=!analysis.benchmark;if(root.hidden)return;
  const benchmark=analysis.benchmark,summary=benchmark.summary,bid=benchmark.benchmark_id||'',description=document.createElement('p');description.className='research-note';
  if(bid==='behavior'||bid==='behavior_1k'){
    description.textContent=summary?`BEHAVIOR-1K / ${summary.eval_time??'—'} 个终局 / 覆盖 ${benchmark.coverage?.scope||'未记录'}。`:'BEHAVIOR-1K 官方基准运行记录；任务执行结果与评分见上方验收详情。';
  }else{
    description.textContent=summary?`RoboDojo / ${summary.eval_time} 个原生有效终局 / 成功率 ${(summary.success_rate*100).toFixed(1)}% / 过程得分 ${summary.score.toFixed(2)}/100 / 覆盖 ${benchmark.coverage?.scope||'未记录'}。此文件未认证为官方完整榜单成绩；原实验墙钟、外部模型用量和费用未上报。`:`${bid&&bid!=='robodojo'?bid+' ':'RoboDojo '}原生客户端运行记录；各任务的 SR、过程得分与覆盖率见下方子试验。`;
  }
  root.append(description);
  if(benchmark.denominator){const details=document.createElement('details'),title=document.createElement('summary'),text=document.createElement('div');title.textContent='原生分母、覆盖范围与来源';text.innerHTML=evidenceMarkup({denominator:benchmark.denominator,coverage:benchmark.coverage,provenance:benchmark.provenance,summary_differences:benchmark.summary_differences},{download:'/api/runs/'+encodeURIComponent(analysis.run_id)+'/analysis'});details.append(title,text);root.append(details);}
  for(const item of analysis.native_videos||[]){if(!item.url?.startsWith(`/api/runs/${analysis.run_id}/artifact/`))continue;const label=document.createElement('p'),video=document.createElement('video');label.textContent=item.name;video.controls=true;video.preload='metadata';video.src=item.url;video.style.maxWidth='100%';root.append(label,video);}
}
const analysisEnvironmentFields=['engine_id','engine_version','evaluator_source','evaluator_version','robot','scene_id','task_id','harness'];
function analysisContextKey(row){return JSON.stringify(analysisEnvironmentFields.map(field=>row[field]||row.backend?.[field]||'unknown'));}
function analysisContextLabel(row){
  const values=JSON.parse(analysisContextKey(row)),[engine,version,source,evaluator,robot,scene,task,harness]=values;
  const engineName={mujoco:'MuJoCo',genesis:'Genesis',unknown:'环境未记录'}[engine]||engine;
  const label=value=>value==='unknown'?'未记录':value;
  const autonomous=String(harness).endsWith(':autonomous'),harnessKind=autonomous?harness.slice(0,-11):harness;
  const harnessName={workbench:'工作台视觉闭环',codex_cli:'Codex CLI',claude_code:'Claude Code',kimi_code:'Kimi Code',qwen_code:'Qwen Code',dsh:'DeepSeek Harness',uni_robot_agent:'uni-robot-agent',strands:'Strands Agents',http:'HTTP harness',unknown:'未记录'}[harnessKind]||harnessKind;
  return `${engineName} ${label(version)} / ${label(robot)} / ${label(scene)} / ${label(task)} / 评价 ${label(source)} ${label(evaluator)} / Harness ${harnessName}${autonomous?' / 自主工具编排':''}`;
}
function ensureAnalysisContext(){
  let select=$('#analysis-context');
  if(!select){
    const label=document.createElement('label');label.textContent='物理环境 / 评价契约 / Harness';label.style.gridColumn='1 / -1';
    select=document.createElement('select');select.id='analysis-context';select.setAttribute('aria-label','选择相同后端、版本、机器人、场景与评价任务');
    label.append(select);$('#analysis-model').parentElement.before(label);
    select.addEventListener('change',()=>{updateAnalysisSelections();clearAnalysis('物理环境已切换，请选择模型与任务后重新分析。');});
    $('#analysis-model').addEventListener('change',()=>updateAnalysisSelections());
    const note=$('#results-analysis-form .research-note');if(note)note.textContent='先选择相同物理环境、评价契约与 Harness，再选择模型、任务及方法类型。不同后端、引擎版本、评价版本、机器人、场景或 Harness 分别统计；种子保留为重复样本。每个点为单次实验均值，缺失值不按零计算。';
  }
  return select;
}
function updateAnalysisSelections(){
  const selected=ensureAnalysisContext().value,rows=analysisCatalog.filter(row=>analysisContextKey(row)===selected);
  fillSelect($('#analysis-model'),rows.map(row=>row.model),'请选择同一模型');
  fillSelect($('#analysis-task'),rows.filter(row=>!$('#analysis-model').value||row.model===$('#analysis-model').value).map(row=>row.task),'请选择同一任务');
}
function renderAnalysisCatalogStatus(){
  const form=$('#results-analysis-form');if(!form)return;
  let note=$('#analysis-catalog-status');
  if(!note){note=document.createElement('p');note.id='analysis-catalog-status';note.className='research-note';note.setAttribute('role','status');note.setAttribute('aria-live','polite');form.append(note);}
  const select=ensureAnalysisContext(),empty=analysisCatalogLoaded&&!analysisCatalog.length;
  const text=analysisCatalogLoading?'正在读取跨实验选项，完成时间未知…':analysisCatalogError?'跨实验选项读取失败，请重试。':!analysisCatalogLoaded?'进入跨实验分析后读取可用选项。':empty?'暂无可供分析的实验记录。':'';
  note.textContent=text;note.hidden=!text;
  for(const input of [select,$('#analysis-model'),$('#analysis-task')]){
    input.disabled=analysisCatalogLoading||!!analysisCatalogError||!analysisCatalogLoaded||empty;
    input.setAttribute('aria-busy',String(analysisCatalogLoading));
    if(!analysisCatalogLoaded||empty){const option=document.createElement('option');option.value='';option.textContent=analysisCatalogLoading?'正在读取选项…':analysisCatalogError?'读取失败，请重试':empty?'暂无可用记录':'尚未读取选项';input.replaceChildren(option);}
  }
  const button=$('#refresh-analysis');
  button.dataset.catalogLabel??=button.textContent;
  button.disabled=analysisCatalogLoading||analysisRunning||(!analysisCatalogError&&(!analysisCatalogLoaded||empty));
  button.textContent=analysisCatalogLoading?'正在读取选项…':analysisCatalogError?'重试读取选项':button.dataset.catalogLabel;
}
async function refreshAnalysisCatalog(){
  const generation=++analysisCatalogGeneration;
  if(analysisCatalogError&&$('#results-error').textContent===analysisCatalogError)$('#results-error').hidden=true;
  analysisCatalogLoading=true;analysisCatalogError='';renderAnalysisCatalogStatus();
  try{
    const response=await request('experiments/analysis?limit=1000');if(generation!==analysisCatalogGeneration)return;
    analysisCatalog=response.groups?.length?response.groups:response.runs||[];analysisCatalogLoaded=true;
    const select=ensureAnalysisContext(),previous=select.value,contexts=new Map(analysisCatalog.map(row=>[analysisContextKey(row),row]));
    const first=document.createElement('option');first.value='';first.textContent='请选择同一物理环境、评价契约与 Harness';select.replaceChildren(first);select.value='';
    for(const [key,row] of contexts){const option=document.createElement('option');option.value=key;option.textContent=analysisContextLabel(row);select.append(option);}
    if(contexts.has(previous))select.value=previous;else if(contexts.size===1)select.value=contexts.keys().next().value;
    updateAnalysisSelections();
  }catch(error){if(generation===analysisCatalogGeneration){analysisCatalogError=error.message;resultError(error);}}
  finally{if(generation===analysisCatalogGeneration){analysisCatalogLoading=false;renderAnalysisCatalogStatus();}}
}
function clearAnalysis(message){
  analysisGeneration++;analysisRunning=false;hasAnalysisResults=false;$('#refresh-analysis').disabled=false;$('#analysis-message').textContent=message;$('#analysis-issues').hidden=true;$('#analysis-issues-text').textContent='';$('#analysis-sr-chart')?.replaceChildren();$('#analysis-token-chart').replaceChildren();$('#analysis-time-chart').replaceChildren();$('#analysis-rows').innerHTML='<tr><td colspan="7" class="empty-state">分析结果将在这里展示。</td></tr>';
}
async function runAnalysis(){
  if(analysisCatalogLoading)return;
  if(!analysisCatalogLoaded||analysisCatalogError){await refreshAnalysisCatalog();return;}
  const selectedContext=ensureAnalysisContext().value,model=$('#analysis-model').value,task=$('#analysis-task').value,kind=$('#analysis-kind').value;if(!selectedContext||!model||!task){resultError(new Error('请先选择相同物理环境、模型与任务，再比较推理强度。'));return;}
  const generation=++analysisGeneration;analysisRunning=true;hasAnalysisResults=true;$('#results-error').hidden=true;$('#refresh-analysis').disabled=true;$('#analysis-message').textContent='正在读取真实调用记录与缺失情况…';
  try{const query=new URLSearchParams({model,task,kind,limit:$('#analysis-limit').value});const response=await request(`experiments/analysis?${query}`);if(generation!==analysisGeneration)return;const order={disabled:0,none:0,off:0,minimal:1,low:2,medium:3,high:4,xhigh:5,ultra:6};
    const groups=(response.groups||[]).filter(group=>analysisContextKey(group)===selectedContext&&group.model===model&&group.task===task&&group.kind===kind).sort((a,b)=>(order[a.reasoning]??99)-(order[b.reasoning]??99)||String(a.reasoning).localeCompare(String(b.reasoning)));
    const points=groups.map(group=>({label:group.reasoning||'未记录',shortLabel:group.reasoning||'未记录',value:group.mean_output_tokens}));
    const srChart=$('#analysis-sr-chart');
    if(srChart)srChart.innerHTML=metricChartMarkup(points.map((point,index)=>({...point,value:metric(groups[index].success_rate)==null?null:+(groups[index].success_rate*100).toFixed(1)})),'按推理强度比较任务成功率 (%)','推理强度');
    $('#analysis-token-chart').innerHTML=metricChartMarkup(points,'按推理强度比较单次实验累计输出 tokens 均值','推理强度');$('#analysis-time-chart').innerHTML=metricChartMarkup(points.map((point,index)=>({...point,value:groups[index].mean_inference_s})),'按推理强度比较单次实验调用总耗时均值','推理强度');
    $('#analysis-rows').innerHTML=groups.length?groups.map(group=>{
      const cps=metric(group.cost_per_success_usd);
      const simMean=metric(group.mean_sim_time_s);
      const qMean=metric(group.mean_q_score);
      const knownCost=metric(group.known_cost_usd);
      return `<tr><td><strong>${escape(group.reasoning||'未记录')}</strong><small>${escape(group.model)}</small><small>${escape(analysisContextLabel(group))}</small></td><td><strong>${metric(group.success_rate)==null?'未记录':(group.success_rate*100).toFixed(1)+'%'}</strong><small>成功 ${numberText(group.succeeded)} / ${numberText(group.runs)} 次${qMean==null?'':' · Q '+qMean.toFixed(3)}</small><small>恢复 ${numberText(group.recovery_runs)} 次${group.false_completion_runs?` · 误报 ${numberText(group.false_completion_runs)} 次`:''}</small></td><td>${simMean==null?'未记录':secondsText(simMean)}<small>有效样本 ${numberText(group.sim_time_samples??0)}</small></td><td>${cps==null?'—':moneyText(cps)}<small>已知总费 ${knownCost==null?'未记录':moneyText(knownCost)}</small></td><td>${numberText(group.output_tokens)}<small>均值 ${numberText(group.mean_output_tokens)} · 总量 ${numberText(group.total_tokens)}</small></td><td>${secondsText(group.inference_s)}<small>均值 ${secondsText(group.mean_inference_s)}</small></td><td>输出 ${numberText(group.missing_output_runs)}<small>调用耗时 ${numberText(group.missing_inference_runs)}</small></td></tr>`;
    }).join(''):'<tr><td colspan="7" class="empty-state">筛选范围内没有可比较的运行。</td></tr>';
    $('#analysis-message').textContent=`当前物理环境内 ${groups.reduce((sum,group)=>sum+group.runs,0)} 条已结束实验，${groups.length} 个推理强度组。${groups.length?analysisContextLabel(groups[0])+'。':''}不同后端、评价契约与 Harness 分别统计；未知历史字段显示“未记录”。${response.aggregation_scope==='leaf_runs_only'?'统计仅累计实际执行的子试验，排除父实验重复汇总。':''}缺失用量不作为 0，均值仅使用对应字段完整的实验。`;
    $('#analysis-issues').hidden=!response.issues?.length;if(response.issues?.length)updateEvidencePages($('#analysis-issues-text'),response.issues,{context:selectedContext+'/'+model+'/'+task+'/'+kind,rowMarkup:issue=>`<p class="ev-issue">${escape(evidenceMessage(issue))}</p>`});
  }catch(error){if(generation===analysisGeneration){resultError(error);$('#analysis-message').textContent=error.message;}}finally{if(generation===analysisGeneration){analysisRunning=false;renderAnalysisCatalogStatus();}}
}
