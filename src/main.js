import {initCameraGestures} from './camera_gestures.js';
import {capabilityReadNote,capabilitySettingText,documentedReasoning,reasoningSourceLink} from './model_reasoning.js';
import './camera_gestures.css';
import {registerStaticCache} from './request_progress.js';
import {workspaceFetch as fetch,createStatePoller,setConnectionPhase} from './connection_state.js';
import './connection_state.css';
import {initWorkspaceSession,workspaceSession} from './workspace_session.js';
import {createMainViewer} from './main_viewer.js';
import {engineLabel} from './engine_label.js';
import {setActionLabel} from './action_label.js';
import {cameraDisplayLabel} from './camera_labels.js';
import {createRouterEditor,routerConfigError,routerStrategyLabel} from './model_router.js';
import {createCatalogModelPicker,managedCatalogRef} from './catalog_model_picker.js';
import {renderConnectionResult,createDiagnosticEpoch,diagnosticMessage} from './model_diagnostics.js';
import './model_diagnostics.css';
import './router_trace.css';
import './rounds.css';
import {renderRoundTimeline} from './rounds.js';
import './style.css';
import './research.css';
import {initResearch,renderResearch,renderRunVideo,renderRunTimer,reloadResearchCatalog} from './research.js';
import {initSimulators,renderSimulator} from './simulators.js';
import {simulationRequest,isSimulationLoading,cancelSimulationWait} from './simulation_request.js';
import {initLoadingProgress,renderLoadingProgress} from './loading_progress.js';
import './workspace_portal.css';
import {initEnvironment,renderEnvironment} from './environment.js';
import {initLayout} from './layout.js';
import {initRepair,renderRepair} from './repair.js';
import {initMultiarm,renderMultiarm,updateModelCatalog} from './multiarm.js';
import {setTaskDraft} from './task_drafts.js';
import {harnessNames,harnessModeNames,providerNames,effectiveHarness,harnessCompatibility,harnessReasoningError,harnessModeError,agentContractText} from './agent_harness.js';
import {createAutonomyToolEditor,renderAutonomyActivity} from './autonomy_ui.js';
import './autonomy.css';
import {initStudio,renderStudio} from './studio.js';
import './studio_surfaces.css';
import './studio.css';
import './radix.css';
import './tieract.css';
import './workbench_reference.css';
import './app_shell.css';
import {initManual} from './manual.js';
import {initSkills} from './skills.js';
import './ui_polish.css';

registerStaticCache();

function behaviorScore(evaluation){
  if(!evaluation)return '尚无原生评价';
  const q=typeof evaluation.q_score==='number'?evaluation.q_score:evaluation.q_score?.final;
  return `完全成功：${evaluation.success===true?'是':evaluation.success===false?'否':'未判定'} / 目标完成 Q：${Number.isFinite(q)?q.toFixed(3):'未返回'}`;
}

let benchmarksMod=null,behaviorMod=null,benchmarksPromise=null,benchmarksCallbacks={},behaviorCallbacks={},latestBenchState=null;
function ensureBenchmarks({open=false}={}){
  if(benchmarksMod&&behaviorMod)return Promise.resolve();
  if(!benchmarksPromise){
    const benchHost=$('#benchmarks-view');
    if(benchHost&&!benchHost.children.length)benchHost.innerHTML='<div class="ta-skeleton-shell" role="status" aria-live="polite"><p class="ta-skeleton-label">正在加载官方基准模块…</p><div class="ta-skeleton-bar"></div><div class="ta-skeleton-row"><div class="ta-skeleton-card"></div><div class="ta-skeleton-card"></div><div class="ta-skeleton-card"></div></div></div>';
    benchmarksPromise=Promise.all([import('./benchmarks.js'),import('./behavior.js')]).then(([bMod,behMod])=>{
      benchmarksMod=bMod;behaviorMod=behMod;
      benchmarksMod.initBenchmarks(benchmarksCallbacks);
      behaviorMod.initBehavior(behaviorCallbacks);
      if(latestBenchState){benchmarksMod.renderBenchmarks(latestBenchState);behaviorMod.renderBehavior(latestBenchState);}
      if(open)document.querySelector('[data-page="benchmarks"]')?.click();
    }).catch(error=>{benchmarksPromise=null;toast('官方基准模块加载失败：'+(error?.message||error));});
  }
  return benchmarksPromise;
}
function initBenchmarks(callbacks={}){
  benchmarksCallbacks=callbacks;
  const nav=$('.workspace-nav'),main=$('main');if(!nav||!main)return;
  let navigation=nav.querySelector('[data-page="benchmarks"]');
  if(!navigation){
    navigation=document.createElement('button');navigation.type='button';navigation.className='secondary';navigation.dataset.page='benchmarks';navigation.textContent='官方基准';
    const span=document.createElement('span');span.textContent='ROBODOJO / BEHAVIOR';navigation.append(span);
    const navDetail=nav.querySelector('.nav-detail');if(navDetail)nav.insertBefore(navigation,navDetail);else nav.append(navigation);
  }
  if(!$('#benchmarks-view')){
    const root=document.createElement('section');root.className='benchmarks-view';root.id='benchmarks-view';root.hidden=true;root.setAttribute('aria-label','原生基准评测');
    main.insertBefore(root,main.querySelector('footer'));
  }
  navigation.addEventListener('click',()=>{if(!benchmarksMod)void ensureBenchmarks({open:true});});
  if(/^#\/?benchmarks(?:$|\/)/.test(location.hash))void ensureBenchmarks({open:true});
}
function renderBenchmarks(s){
  latestBenchState=s;
  if(benchmarksMod){benchmarksMod.renderBenchmarks(s);return;}
  if(s?.benchmark?.active||!$('#benchmarks-view')?.hidden)void ensureBenchmarks();
}
function initBehavior(callbacks={}){behaviorCallbacks=callbacks;}
function renderBehavior(s){
  latestBenchState=s;
  if(behaviorMod){behaviorMod.renderBehavior(s);return;}
  if(s?.behavior_benchmark?.active)void ensureBenchmarks();
}

let rsiMod=null,rsiPromise=null,rsiCallbacks=null,latestRsiState=null;
function ensureRsi(){
  if(rsiMod)return Promise.resolve(rsiMod);
  if(!rsiPromise){
    rsiPromise=import('./rsi.js').then(async mod=>{
      rsiMod=mod;
      await mod.initRsi(rsiCallbacks||{});
      if(latestRsiState)mod.renderRsi(latestRsiState);
      return mod;
    }).catch(error=>{rsiPromise=null;toast('实验编排模块加载失败：'+(error?.message||error));return null;});
  }
  return rsiPromise;
}
function initRsi(callbacks){
  rsiCallbacks=callbacks;
  document.addEventListener('tieract:workflow-route',event=>{if(event.detail?.kind==='experiments')void ensureRsi();});
  if(/^#\/?rsi\/experiments(?:$|\/)/.test(location.hash))void ensureRsi();
}
function renderRsi(s){
  latestRsiState=s;
  if(rsiMod){rsiMod.renderRsi(s);return;}
  if(s?.research?.active||s?.experiment?.active||(!$('#rsi-view')?.hidden&&!$('#rsi-legacy')?.hidden))void ensureRsi();
}
async function reloadRsiCatalog(engine){
  if(!rsiMod)return true;
  return rsiMod.reloadRsiCatalog(engine);
}

let hpMod=null,hpPromise=null,hpCallbacks=null,latestHpState=null;
function ensureHarnessPAI(){
  if(hpMod)return Promise.resolve(hpMod);
  if(!hpPromise){
    hpPromise=import('./harnesspai.js').then(mod=>{
      hpMod=mod;
      mod.initHarnessPAI(hpCallbacks||{});
      if(latestHpState)mod.renderHarnessPAI(latestHpState);
      return mod;
    }).catch(error=>{hpPromise=null;toast('HarnessPAI 模块加载失败：'+(error?.message||error));return null;});
  }
  return hpPromise;
}
function initHarnessPAI(callbacks){
  hpCallbacks=callbacks;
  document.addEventListener('tieract:workflow-route',event=>{if(event.detail?.kind==='experiments')void ensureHarnessPAI();});
  if(/^#\/?rsi\/experiments(?:$|\/)/.test(location.hash))void ensureHarnessPAI();
}
function renderHarnessPAI(s){
  latestHpState=s;
  if(hpMod){hpMod.renderHarnessPAI(s);return;}
  if(s?.harnesspai?.active||(!$('#rsi-view')?.hidden&&!$('#rsi-legacy')?.hidden))void ensureHarnessPAI();
}

let labMounted=false,labPromise=null,labCallbacks=null,pendingLiberoConfigure=false;
function ensureLab(){
  if(labMounted)return Promise.resolve();
  if(!labPromise){
    const host=$('#lab-view');
    if(host&&!host.children.length)host.innerHTML='<div class="ta-skeleton-shell" role="status" aria-live="polite"><p class="ta-skeleton-label">正在加载训练与评测模块…</p><div class="ta-skeleton-bar"></div><div class="ta-skeleton-row"><div class="ta-skeleton-card"></div><div class="ta-skeleton-card"></div><div class="ta-skeleton-card"></div></div></div>';
    labPromise=import('./lab_bundle.js').then(mod=>{
      labMounted=true;
      mod.mountLab(labCallbacks||{});
      if(pendingLiberoConfigure){
        pendingLiberoConfigure=false;
        window.dispatchEvent(new CustomEvent('tieract:configure-libero-harness'));
      }
    }).catch(error=>{
      labPromise=null;
      if(host&&!labMounted)host.innerHTML='<p class="rsi-alert" role="alert">训练与评测模块加载失败，请重试。</p>';
      toast('训练与评测模块加载失败：'+(error?.message||error));
    });
  }
  return labPromise;
}
function initLab(callbacks){
  labCallbacks=callbacks;
  window.addEventListener('tieract:configure-libero-harness',()=>{
    if(!labMounted){pendingLiberoConfigure=true;void ensureLab();}
  });
  document.querySelector('[data-page="lab"]')?.addEventListener('click',()=>{if(!labMounted)void ensureLab();});
  document.addEventListener('tieract:need-lab',()=>{if(!labMounted)void ensureLab();});
  if(/^#\/?lab(?:$|\/)/.test(location.hash))void ensureLab();
}

let rhMounted=false,rhPromise=null,rhRoot=null,pendingWorkflowRoute=null;
function ensureRobotWorkflow(){
  if(rhMounted||!rhRoot)return Promise.resolve();
  if(!rhPromise){
    if(!rhRoot.children.length)rhRoot.innerHTML='<div class="ta-skeleton-shell" role="status" aria-live="polite"><p class="ta-skeleton-label">正在加载智能体工作流模块…</p><div class="ta-skeleton-bar"></div><div class="ta-skeleton-row"><div class="ta-skeleton-card"></div><div class="ta-skeleton-card"></div><div class="ta-skeleton-card"></div></div></div>';
    rhPromise=import('./robot_harness_ui.js').then(mod=>{
      rhMounted=true;
      mod.installRobotWorkflow(rhRoot);
      if(pendingWorkflowRoute)document.dispatchEvent(new CustomEvent('tieract:workflow-route',{detail:pendingWorkflowRoute}));
    }).catch(error=>{rhPromise=null;toast('智能体工作流模块加载失败：'+(error?.message||error));});
  }
  return rhPromise;
}
function installRobotWorkflow(root){
  rhRoot=root;
  if(!root)return;
  document.addEventListener('tieract:workflow-route',event=>{
    pendingWorkflowRoute=event.detail;
    if(!rhMounted&&event.detail?.kind!=='experiments')void ensureRobotWorkflow();
  });
  document.querySelector('[data-page="rsi"]')?.addEventListener('click',()=>{
    if(!rhMounted&&!/^#\/?rsi\/experiments(?:$|\/)/.test(location.hash))void ensureRobotWorkflow();
  });
  if(/^#\/?rsi(?:$|\/(?!experiments\b))/.test(location.hash))void ensureRobotWorkflow();
}

const icons={
  cube:'<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9L12 3Z"/><path d="m4 7.5 8 4.5 8-4.5M12 12v9M8 5.2l8 4.6"/>',
  help:'<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 5 .4c0 1.6-2.5 1.9-2.5 3.6m0 3h.01"/>',
  reset:'<path d="M4 9a8 8 0 1 1 0 6M4 4v5h5"/>', focus:'<path d="M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5"/><circle cx="12" cy="12" r="3"/>',
  spark:'<path d="m12 3 2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2L12 3Zm7 0v4m-2-2h4"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10h.01"/>', mouse:'<rect x="6" y="3" width="12" height="18" rx="6"/><path d="M12 7v4"/>',
  pause:'<path d="M8 5v14M16 5v14"/>', play:'<path d="m8 4 12 8-12 8V4Z"/>', arrow:'<path d="M12 19V5m-6 6 6-6 6 6"/>',
  route:'<circle cx="5" cy="5" r="2"/><circle cx="19" cy="19" r="2"/><path d="M9 5h6a4 4 0 0 1 0 8H9a3 3 0 0 0 0 6h6"/>'
};
const icon=name=>`<svg viewBox="0 0 24 24" aria-hidden="true">${icons[name]||''}</svg>`;
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));
document.querySelectorAll('[data-icon-before]').forEach(el=>el.insertAdjacentHTML('afterbegin',icon(el.dataset.iconBefore)));
const $=s=>document.querySelector(s);
let state=null, generation=-1, activeRobot='', connected=false, busy=false, toastTimer, lastTaskKey='', lastEvent=0;
let agentConfig=null, lastObservation=-1, lastHistory='';
let stopPending=false;
setConnectionPhase('initial');
let renderedModelContext='';
let catalogSession='',catalogLoading=false,catalogPromise=null;
function reloadWorkspaceCatalog(){
  if(catalogPromise)return catalogPromise;
  catalogLoading=true;
  catalogPromise=(async()=>{
    const session=state?.session_id,engine=state?.backend?.engine_id;
    try{
      const response=await fetch('/api/models');if(!response.ok)throw new Error('模型目录读取失败');
      const models=await response.json();
      if(session!==state?.session_id||engine!==state?.backend?.engine_id)return false;
      const refreshed=await Promise.all([reloadResearchCatalog(engine),reloadRsiCatalog(engine)]);
      if(refreshed.some(result=>result===false)||session!==state?.session_id||engine!==state?.backend?.engine_id)return false;
      updateModelCatalog(models,state?.model);catalogSession=session||'';return true;
    }catch(error){toast(error.message);return false;}
    finally{catalogLoading=false;catalogPromise=null;enableControls();}
  })();
  return catalogPromise;
}
const frame=$('#sim-frame');
frame.title='左键拖动旋转；Shift + 左键或中键拖动平移，也可选择平移模式；滚轮缩放。';
const viewerNotice=document.createElement('div');viewerNotice.className='viewer-notice';viewerNotice.hidden=true;
const viewerReason=document.createElement('span'),viewerRetry=document.createElement('button');
viewerReason.setAttribute('role','status');viewerRetry.type='button';viewerRetry.className='secondary';viewerRetry.textContent='重连画面';
viewerNotice.append(viewerReason,viewerRetry);$('.viewport-header').append(viewerNotice);
const mainViewer=createMainViewer({frame,onStatus:status=>{
  $('#viewport').dataset.frameState=status.mode;
  if(!connected)return;
  const placeholder=$('#scene-error');
  placeholder.dataset.viewState=status.visible?'ready':status.error?'error':'loading';
  placeholder.hidden=status.visible;
  if(!status.visible){
    const title=status.error?'主视图未就绪':'正在接收主视图';
    const signature=title+'\n'+status.error;
    if(placeholder.dataset.frameMessage!==signature){
      placeholder.dataset.frameMessage=signature;
      const heading=document.createElement('strong'),reason=document.createElement('p');heading.textContent=title;reason.textContent=status.error;
      placeholder.replaceChildren(heading);if(status.error){const retry=document.createElement('button');retry.type='button';retry.className='secondary';retry.textContent='重连画面';retry.addEventListener('click',()=>mainViewer.retry());placeholder.append(reason,retry);}
    }
  }
  viewerNotice.hidden=!status.visible||!status.error;viewerReason.textContent=status.error;
}});
viewerRetry.addEventListener('click',()=>{if($('#connection').dataset.connection==='unauthorized')location.assign('/login');else if(!connected)poll();else mainViewer.retry();});
// Pause only delivery to this hidden tab; state polling and server work continue.
function syncMainViewerVisibility(){
  if(document.hidden===true)mainViewer.suspend();
  else if(connected&&state?.ready)mainViewer.update(state);
}
document.addEventListener('visibilitychange',syncMainViewerVisibility);
// Switching to evaluation/results should stop the invisible MJPEG download too.
const workbenchView=document.getElementById('workspace-view');
if(workbenchView)new MutationObserver(syncMainViewerVisibility).observe(workbenchView,{attributes:true,attributeFilter:['hidden']});
const defaultViews=[{id:'perspective',label:'透视'},{id:'top',label:'俯视'},{id:'front',label:'正视'},{id:'wrist',label:'腕部'}];
const cameraLabels={front:'前方相机',side:'侧方相机',wrist:'腕部相机',head:'头部相机',left_wrist:'左腕相机',right_wrist:'右腕相机'};
let viewPresetSignature='',cameraGridSignature='';
function viewPresets(current){
  if(!current?.backend?.capabilities?.includes('view'))return [];
  return Array.isArray(current.view_presets)?current.view_presets.filter(item=>item&&typeof item.id==='string'&&typeof item.label==='string'):defaultViews.filter(item=>item.id!=='wrist'||current.has_wrist_camera);
}
function renderViewPresets(current){
  const presets=viewPresets(current),signature=JSON.stringify(presets),root=$('.view-switch');
  if(signature!==viewPresetSignature){
    viewPresetSignature=signature;root.replaceChildren();
    for(const preset of presets){const button=document.createElement('button');button.type='button';button.dataset.view=preset.id;button.textContent=cameraDisplayLabel(preset.id,preset.label);button.title=preset.label===preset.id?preset.id:`${preset.label}\n${preset.id}`;button.setAttribute('aria-pressed','false');button.addEventListener('click',()=>operate({action:'view',view:preset.id}));root.append(button);}
  }
  root.hidden=!presets.length;
  $('.viewport-bottom > span').hidden=!current?.backend?.capabilities?.includes('camera');
  const dragModes=document.querySelector('.camera-drag-modes');if(dragModes)dragModes.hidden=!current?.backend?.capabilities?.includes('camera');
  $('#view-reset').hidden=!presets.length;
  $('#view-reset').title=presets.length?'恢复 '+presets[0].label:'当前环境没有可选视角';
  return presets;
}
function renderObservationCameras(names,sourceName,source,valid){
  const cameras=[...new Set(names.filter(name=>typeof name==='string'&&name.length>0))];
  const signature=JSON.stringify(cameras),root=$('.camera-grid');
  if(signature!==cameraGridSignature){
    cameraGridSignature=signature;root.replaceChildren();
    for(const [index,name] of cameras.entries()){
      const figure=document.createElement('figure'),box=document.createElement('div'),img=document.createElement('img'),placeholder=document.createElement('span');
      img.dataset.camera=name;img.alt=cameraDisplayLabel(name,cameraLabels[name]||name)+'相机观察';img.title=name;placeholder.textContent='等待观察';box.append(img,placeholder);
      const caption=document.createElement('figcaption'),label=document.createElement('span');
      label.textContent=cameraDisplayLabel(name,cameraLabels[name]||name);caption.title=name;caption.append(label);figure.append(box,caption);root.append(figure);
    }
  }
  root.classList.toggle('single-camera',cameras.length===1);
  for(const img of root.querySelectorAll('img')){img.hidden=!valid;img.nextElementSibling.hidden=valid;if(valid)img.src=`/api/${sourceName}/camera/${encodeURIComponent(img.dataset.camera)}?observation=${source.observation_id}`;else img.removeAttribute('src');}
}
const environmentBudget=document.createElement('label');environmentBudget.className='environment-budget';environmentBudget.hidden=true;
environmentBudget.innerHTML='环境动作预算 <input id="agent-environment-steps" type="number" min="1" max="10000" step="1" value="120" required> 步';
$('#agent-record-video').closest('label').after(environmentBudget);
const simulationBudget=document.createElement('label');simulationBudget.className='environment-budget';
simulationBudget.innerHTML='任务仿真预算 <input id="agent-sim-budget" type="number" min="1" value="120" required> 秒 / 推理时物理暂停';
environmentBudget.after(simulationBudget);
const executionBudget=document.createElement('details');executionBudget.className='execution-budget';executionBudget.id='agent-execution-budget';
executionBudget.innerHTML='<summary>单动作执行保护 / 墙钟时间</summary><label class="environment-budget">总执行上限 <input id="agent-action-timeout" type="number" min="1" value="600" required> 秒</label><label class="environment-budget">无进展上限 <input id="agent-action-stall" type="number" min="1" value="45" required> 秒</label><p class="config-help">达到任一上限后停止旧动作；自动分析开启时重新观察与规划。与请求超时、仿真预算分别生效。</p>';
simulationBudget.after(executionBudget);
function toast(text){$('#toast').textContent=text;$('#toast').classList.add('visible');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').classList.remove('visible'),3500);}
async function api(payload){
  if(payload.action!=='stop'&&(state?.resource_wait?.status==='waiting'||state?.workspace?.queue?.status==='waiting'))throw new Error('正在等待资源，操作未提交；停止操作仍可用。');
  return simulationRequest('/api/command',payload,{before:state,onPending:message=>toast(message)});
}
async function agentApi(path,payload,options={}){
  const response=await fetch(`/api/agent/${path}`,{...(payload===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}),...options});
  const data=await response.json();
  if(!response.ok){const detail=data.detail;throw new Error(typeof detail==='string'?detail:Array.isArray(detail)?detail.map(e=>e.msg).join('；'):'Agent 请求失败');}
  return data;
}
function enableControls(){
  const resourceWaiting=state?.resource_wait?.status==='waiting'||state?.workspace?.queue?.status==='waiting';
  const enabled=connected&&!busy&&!state?.backend_switching&&!resourceWaiting;
  document.querySelectorAll('.sim-action, [data-model], #reset, #view-reset, #pause, #gripper-open, #gripper-close, #stop, #send, #command, #speed, #apply-scene, #scene-select, #task-select, #scene-seed, #use-task, .viewer-options input, #joint-controls input, [data-view]').forEach(el=>el.disabled=!enabled);
  $('#step').disabled=!enabled||!state?.paused;
  const active=['running','settling'].includes(state?.task?.status);
  document.querySelectorAll('[data-action="home"],[data-action="demo"]').forEach(el=>el.disabled=!enabled||active);
  const takeover=!!(state?.agent?.active||state?.policy?.active||state?.comparison?.active||state?.research?.active||state?.experiment?.active||(state?.benchmark?.active||state?.harnesspai?.active));
  $('#agent-record-video').disabled=!enabled||takeover;
  $('#agent-environment-steps').disabled=!enabled||takeover;
  $('#agent-stop').disabled=!state?.agent?.active;
  $('#agent-one-round').disabled=!enabled||takeover||agentConfig?.harness_mode==='autonomous';
  $('#capture-observation').disabled=!enabled||takeover;
  const agentConfigEditable=state?.agent?.status==='repair_paused'&&!state?.policy?.active&&!state?.comparison?.active&&!state?.research?.active&&!state?.experiment?.active&&!(state?.benchmark?.active||state?.harnesspai?.active);
  $('#agent-settings').disabled=(takeover&&!agentConfigEditable)||busy;
  if(takeover)document.querySelectorAll('[data-model],#joint-controls input,.sim-action,#gripper-open,#gripper-close,#command,#send,#speed,#gravity,#step,#apply-scene,#scene-select,#task-select,#scene-seed').forEach(el=>el.disabled=true);
  const capabilities=state?.backend?.capabilities;
  if(capabilities){for(const el of document.querySelectorAll('[data-action]'))if(!capabilities.includes(el.dataset.action))el.disabled=true;
    const presets=[...document.querySelectorAll('.sim-action')];
    for(const preset of presets)preset.hidden=!capabilities.includes(preset.dataset.action);
    const presetHeading=$('.tasks-heading');if(presetHeading)presetHeading.hidden=!presets.some(preset=>!preset.hidden);
    for(const name of ['contacts','joints','collision'])if(!capabilities.includes('flags'))$(`#show-${name}`).disabled=true;
    if(!capabilities.includes('gravity'))$('#gravity').disabled=true;
    if(!capabilities.includes('instruction'))for(const id of ['#gripper-open','#gripper-close'])$(id).disabled=true;
    for(const [id,action] of [['#reset','reset'],['#pause','pause'],['#speed','speed'],['#step','step'],['#view-reset','view']])if(!capabilities.includes(action))$(id).disabled=true;
    if(!capabilities.includes('control'))document.querySelectorAll('#joint-controls input').forEach(el=>el.disabled=true);
    document.querySelectorAll('[data-view]').forEach(el=>{if(!capabilities.includes('view'))el.disabled=true;});}
  const discrete=['text','discrete'].includes(state?.backend?.action_mode);
  $('#agent-environment-steps').disabled=!enabled||takeover||!discrete;
  $('#agent-sim-budget').disabled=!enabled||takeover||discrete;
  $('#agent-execution-budget').hidden=discrete;
  for(const id of ['#agent-action-timeout','#agent-action-stall'])$(id).disabled=!enabled||takeover||discrete;
  $('#task-budget-apply').disabled=!enabled||takeover||discrete;
  $('#policy-tab').disabled=discrete;$('#joints-tab').disabled=discrete;
  if(discrete)$('#pause').disabled=true;
  if(catalogLoading||state?.session_id!==catalogSession)document.querySelectorAll('[data-model],#apply-scene,#scene-select,#task-select,#scene-seed,#use-task').forEach(el=>el.disabled=true);
  $('#stop').disabled=stopPending||!state?.session_id||(capabilities&&!capabilities.includes('stop'));
}
async function operate(payload,{message=false}={}){
  if(payload.action==='stop'){
    if(stopPending)return;
    stopPending=true;enableControls();
    try{const result=await api(payload);await poll();return result;}
    catch(error){toast(error.message);return null;}
    finally{stopPending=false;enableControls();}
  }
  if(!connected||busy||state?.resource_wait?.status==='waiting'||state?.workspace?.queue?.status==='waiting')return;
  try{
    busy=true;enableControls();
    if(payload.action==='load'){const placeholder=$('#scene-error');placeholder.dataset.viewState='loading';delete placeholder.dataset.frameMessage;placeholder.hidden=false;placeholder.textContent='正在编译模型与加载原生渲染资源…';}
    const result=await api(payload);await poll();if(message)toast(result.message);return result;
  }catch(error){toast(error.message);return null;}
  finally{busy=false;enableControls();if(connected)mainViewer.update(state);}
}
const angular=a=>!a.unit||a.unit==='rad';
const percentage=a=>['command','open_fraction'].includes(a.unit);
const unitText=a=>percentage(a)?'%':angular(a)?'°':['normalized','normalized_command','normalized_controller_command'].includes(a.unit)?'':` ${a.unit}`;
const toDisplay=(a,value)=>a.unit==='command'?value/255*100:a.unit==='open_fraction'?value*100:angular(a)?value*180/Math.PI:value;
const fromDisplay=(a,value)=>a.unit==='command'?value/100*255:a.unit==='open_fraction'?value/100:angular(a)?value*Math.PI/180:value;
const targetText=(a,value)=>`${toDisplay(a,value).toFixed(angular(a)||percentage(a)?1:2)}${unitText(a)}`;
const actualText=a=>typeof a.actual!=='number'||!Number.isFinite(a.actual)?'—':a.unit==='command'?`${(a.actual*2*1000).toFixed(1)} mm`:targetText(a,a.actual);
function activeGripper(current){
  const grippers=(current.actuators||[]).filter(a=>a.is_gripper);
  return grippers.find(a=>a.robot_id===current.active_robot)||grippers.find(a=>!a.robot_id)||(!current.active_robot&&grippers.length===1?grippers[0]:null);
}
function renderGripper(current){
  const gripper=activeGripper(current);$('#gripper-status').textContent=gripper?actualText(gripper):'—';
  $('#gripper-detail').textContent=!gripper||['normalized_command','normalized_controller_command'].includes(gripper.unit)?'夹爪测量未提供':gripper.unit==='open_fraction'?'实际开度 / 0% 闭合 / 100% 张开':gripper.unit==='command'?'两指间距（实际）':angular(gripper)?'夹爪关节（实际）':'夹爪位置（实际）';
}

function buildJoints(){
  const root=$('#joint-controls');root.replaceChildren();
  state.actuators.forEach((a,localIndex)=>{
    const row=document.createElement('div');row.className='joint-control';
    const header=document.createElement('div');header.className='joint-header';
    const label=document.createElement('label');label.htmlFor=`joint-${a.index}`;
    const finger=Object.entries({thumb:'拇指',index:'食指',middle:'中指',ring:'无名指',little:'小指'}).find(([key])=>a.name.includes(key));
    const nativeLabel={arm_dx:'末端 ΔX',arm_dy:'末端 ΔY',arm_dz:'末端 ΔZ',arm_drx:'末端旋转 X',arm_dry:'末端旋转 Y',arm_drz:'末端旋转 Z',gripper_command:'夹爪命令',base_vx_command:'底盘前后',base_vy_command:'底盘侧移',base_yaw_command:'底盘旋转',torso_command:'躯干升降',base_mode:'底盘模式'};
    const jointLabel=['normalized_command','normalized_controller_command'].includes(a.unit)?(nativeLabel[a.name]||a.name):finger?`${finger[1]} / ${a.name.split('_').at(-1)}`:a.is_gripper?'夹爪':`关节 ${localIndex+1}`;
    label.innerHTML=`<b>${a.is_gripper?'G':String(a.index+1).padStart(2,'0')}</b><span>${jointLabel}<small>${a.name}</small></span>`;
    const output=document.createElement('output');output.id=`target-${a.index}`;output.textContent=targetText(a,a.target);header.append(label,output);
    const input=document.createElement('input');input.type='range';input.id=`joint-${a.index}`;input.min=String(Math.ceil(toDisplay(a,a.min)*100)/100);input.max=String(Math.floor(toDisplay(a,a.max)*100)/100);input.step=angular(a)||percentage(a)?'.1':'.01';input.value=String(toDisplay(a,a.target));input.setAttribute('aria-label',a.is_gripper?'夹爪目标':`关节 ${a.index+1} 目标`);
    input.setAttribute('aria-label',`${jointLabel} ${angular(a)?'目标角度':'目标值'}`);
    input.addEventListener('input',()=>{output.textContent=targetText(a,fromDisplay(a,Number(input.value)));input.dataset.editing='true';});
    input.addEventListener('change',async()=>{input.dataset.editing='false';await operate({action:'control',index:a.index,value:fromDisplay(a,Number(input.value))});});
    const meta=document.createElement('div');meta.className='joint-meta';meta.innerHTML=`<span>${toDisplay(a,a.min).toFixed(angular(a)?0:2)}${unitText(a)}</span><span id="actual-${a.index}">实际 ${actualText(a)}</span><span>${toDisplay(a,a.max).toFixed(angular(a)?0:2)}${unitText(a)}</span>`;
    row.append(header,input,meta);root.append(row);
  });
  $('#engine-version').textContent=`${engineLabel(state.backend?.engine_id,state.engine)} ${state.version}`;$('#watermark-version').textContent=state.version;
  $('#viewer-engine').textContent=`${engineLabel(state.backend?.engine_id,state.engine).toUpperCase()} VIEWER`;
  frame.alt=`${engineLabel(state.backend?.engine_id,state.engine)} 原生仿真实时画面`;
  const watermark=$('#watermark-engine');if(watermark)watermark.textContent=engineLabel(state.backend?.engine_id,state.engine);
  $('#actuator-count').textContent=`${state.nu} 个`;$('#mesh-count').textContent=state.meshes==null?'—':`${state.meshes} 个`;$('#timestep').textContent=['text','discrete'].includes(state.backend?.action_mode)?'按环境动作推进':`${(state.timestep*1000).toFixed(1)} ms`;
    $('#model-source').href=state.source;$('#model-source').textContent='官方模型来源 ↗';$('#scene-name').textContent=state.name;
  document.querySelectorAll('[data-model]').forEach(el=>{const selected=el.dataset.model===state.model;el.classList.toggle('selected',selected);el.setAttribute('aria-pressed',String(selected));});
  $('#gripper-label').textContent=(state.robots||[]).length>1?'当前臂夹爪':percentage(activeGripper(state)||{})?'夹爪开度':'夹爪角度';lastTaskKey='';
}
function renderTask(){
  const task=state.task,key=JSON.stringify(task.steps)+task.title,plan=$('#plan');
  if(!task.steps.length){plan.hidden=true;$('#empty-plan').hidden=false;lastTaskKey='';return;}
  plan.hidden=false;$('#empty-plan').hidden=true;
  if(key!==lastTaskKey){
    lastTaskKey=key;plan.replaceChildren();
    const title=document.createElement('div');title.className='plan-title';title.textContent=task.title;plan.append(title);
    const track=document.createElement('div');track.className='progress-track';track.innerHTML='<div class="progress-fill" id="progress-fill"></div>';plan.append(track);
    task.steps.forEach((step,i)=>{const row=document.createElement('div');row.className='plan-step';const number=document.createElement('span');number.className='step-number';number.textContent=i+1;const label=document.createElement('div');label.className='step-content';label.textContent=step;row.append(number,label);plan.append(row);});
    const result=document.createElement('div');result.id='task-result';result.className='task-result';plan.append(result);
  }
  document.querySelectorAll('.plan-step').forEach((el,i)=>{el.classList.toggle('active',i===task.step&&task.status==='running');el.classList.toggle('done',i<task.step||task.status==='complete');el.querySelector('.step-number').textContent=i<task.step||task.status==='complete'?'✓':i+1;});
  $('#progress-fill').style.width=`${task.progress*100}%`;
  const status={running:'控制序列执行中',settling:'等待关节收敛至目标',complete:'✓ 已完成，实际关节已达到目标容差。',failed:'目标未达到，请检查关节限制或碰撞。',cancelled:'动作计划已被手动控制中断。'};
  if(state.backend?.action_mode==='native'){status.complete='✓ 本次原生动作已执行。'+(state.backend?.engine_id==='omnigibson'?behaviorScore(state.evaluation):'任务成功以环境判定为准。');status.settling='等待原生物理步骤执行完成';}
  $('#task-result').textContent=task.status==='failed'&&task.message?task.message:status[task.status]||task.status;
}
function renderState(){
  const modelContext=JSON.stringify([state.session_id,state.backend?.engine_id,state.model]);
  if(state.generation!==generation||state.active_robot!==activeRobot||modelContext!==renderedModelContext){generation=state.generation;activeRobot=state.active_robot;renderedModelContext=modelContext;lastEvent=0;$('#event-log').replaceChildren();buildJoints();}
  const discrete=['text','discrete'].includes(state.backend?.action_mode);
  const textEnvironment=state.backend?.action_mode==='text';
  $('.scene-column').dataset.actionMode=state.backend?.action_mode||'tcp_pose';
  $('.viewport-panel').hidden=textEnvironment;$('.telemetry').hidden=textEnvironment;
  frame.alt=textEnvironment?'原生文字观察预览（用于视频与回放）':`${engineLabel(state.backend?.engine_id,state.engine)} 原生相机画面`;
  const presets=renderViewPresets(state);
  const nextFrameTitle=state.backend?.capabilities?.includes('camera')?'左键拖动旋转；Shift + 左键或中键拖动平移，也可选择平移模式；滚轮缩放。':textEnvironment?'任务观察与可执行动作显示在环境交互面板。':discrete?'使用环境交互中的原生导航命令改变视角。':presets.length?'通过下方按钮切换真实相机；此环境不提供自由拖拽视角。':'当前为原生固定相机画面。';
  if(mainViewer.setBaseTitle)mainViewer.setBaseTitle(nextFrameTitle);else if(frame.title!==nextFrameTitle)frame.title=nextFrameTitle;
  environmentBudget.hidden=!discrete;simulationBudget.hidden=discrete;
  $('#connection').replaceChildren(document.createElement('i'),document.createTextNode(`${engineLabel(state.backend?.engine_id,state.engine)} 已连接`));$('#fps').textContent=`${state.fps.toFixed(0)} FPS`;$('#sim-time').textContent=discrete?`第 ${state.steps} 步`:`t = ${state.time.toFixed(3)} s`;
  const active=['running','settling'].includes(state.task.status);
  $('#scene-status').textContent=state.paused?'物理暂停':active?(state.task.steps[state.task.step]||'执行中'):'物理运行';
  $('#status-dot').classList.toggle('running',!state.paused);$('#robot-status').innerHTML=`<i></i>${state.paused?'已暂停':active?'执行中':'运行中'}`;
  $('#physics-rate').textContent=discrete?`按原生命令推进 / ${state.steps} 步`:`${(1/state.timestep).toFixed(0)} Hz / ${state.steps} 步`;
  $('#position').textContent=state.tcp.map(v=>v.toFixed(3)).join(' / ');$('#contact-count').textContent=state.contacts??'—';
  const contactLabel=$('#contact-label'),contactScope=$('#contact-scope');
  if(contactLabel)contactLabel.textContent=state.contact_scope==='active_robot'?'机械臂接触':'接触数量';
  if(contactScope)contactScope.textContent=state.contact_scope==='not_reported'?'当前 SDK 未提供接触总数':state.contact_scope==='active_robot'?'当前机械臂的接触点':'全场接触点 / 由物理引擎计算';
  renderGripper(state);
  for(const id of ['#position','#gripper-status','#contact-count'])$(id).closest('.telemetry-cell').hidden=discrete;
  $('.viewer-options').hidden=discrete||!state.backend?.capabilities?.some(name=>['flags','gravity'].includes(name));$('.playback-controls').hidden=discrete;$('.viewport-bottom').hidden=discrete||(!presets.length&&!state.backend?.capabilities?.includes('camera'));
  $('.speed-label').hidden=!!state.backend?.capabilities&&!state.backend.capabilities.includes('speed');
  $('#joints-tab').hidden=discrete;$('#policy-tab').hidden=discrete;
  $('#joints-tab').textContent='手动';$('#joints-tab').title=state.actuators.some(a=>a.unit==='normalized_command')?'原生命令':'关节控制';
  if(discrete&&$('#agent-tab').getAttribute('aria-selected')!=='true')selectTab('agent');
  $('[data-stage="observing"]').title=discrete?'环境观察':'相机观察';$('[data-stage="executing"]').title=discrete||state.backend?.action_mode==='native'?'原生控制':'IK 执行';
  $('#frame-info').textContent=`渲染与物理帧 ${state.render_ms.toFixed(0)} ms`;
  setActionLabel($('#pause'),state.paused?'继续物理':'暂停物理',{icon:icon(state.paused?'play':'pause')});
  $('#speed').value=String(state.speed);$('#gravity').checked=state.gravity;
  for(const key of ['contacts','joints','collision'])$(`#show-${key}`).checked=state.flags[key];
  const viewNames={perspective:'透视视图',top:'俯视视图',front:'正视视图',wrist:'腕部相机',custom:'自由视图'};$('#view-tag').textContent=presets.find(item=>item.id===state.view)?.label||viewNames[state.view]||'原生相机';
  document.querySelectorAll('[data-view]').forEach(el=>{const selected=el.dataset.view===state.view;el.classList.toggle('selected',selected);el.setAttribute('aria-pressed',String(selected));});
  state.actuators.forEach(a=>{const input=$(`#joint-${a.index}`);if(input.dataset.editing!=='true'){input.value=String(toDisplay(a,a.target));$(`#target-${a.index}`).textContent=targetText(a,a.target);}$(`#actual-${a.index}`).textContent=`实际 ${actualText(a)}`;});
  if(state.events.length&&state.events.at(-1).id!==lastEvent){lastEvent=state.events.at(-1).id;const log=$('#event-log');log.replaceChildren();state.events.slice(-6).reverse().forEach(e=>{const row=document.createElement('p');row.className=e.kind;row.textContent=e.message;log.append(row);});}
  renderTask();renderAgent();enableControls();renderResearch(state);renderRsi(state);renderHarnessPAI(state);renderRepair(state);renderMultiarm(state,{disabled:!connected||busy});renderSimulator(state);renderEnvironment(state);renderBenchmarks(state);renderBehavior(state);
  renderStudio(state);
  lockResourceActions();
  if(state.session_id&&state.session_id!==catalogSession&&!catalogLoading)reloadWorkspaceCatalog();
}
function lockResourceActions(){
  if(state?.resource_wait?.status!=='waiting'&&state?.workspace?.queue?.status!=='waiting')return;
  // Existing renderers restore their own locks on the next confirmed state.
  // Keep stop and the loading cancellation available while retaining old frames.
  document.querySelectorAll('#send,#agent-one-round,#capture-observation,#policy-start,#policy-one-chunk,#compare-start,#rsi-run-start,#rsi-run-once,#rsi-experiment-start,#rsi-restore-frame,#hp-start,#repair-start,#repair-validate,#repair-apply,#repair-rollback,#repair-resume,.benchmark-form .primary-button,#behavior-start,#environment-panel button,#environment-panel input,#environment-panel textarea,#active-robot').forEach(node=>node.disabled=true);
}
function renderAgent(){
  const agent=state.agent;if(!agent)return;
  const names={idle:'Agent 等待',observing:'Agent 观察中',thinking:'Agent 决策中',executing:'Agent 执行中',repairing:'故障暂停 / 正在诊断',repair_paused:'故障暂停 / 等待处理',retrying:'重试当前轮',verifying:'Agent 核验中',replan:'未通过核验 / 重新决策',unverified:'未通过环境验收',verified:'评价器确认成功',model_done:'模型自报完成（非验收）',blocked:'模型无法继续',failed:'环境判定任务失败',error:'调用或执行失败',stopped:'Agent 已停止',round_complete:'本轮已结束',limit:'已达到运行预算'};
  $('#agent-status').textContent=names[agent.status]||agent.status;
  // Only this exact backend template is repetitive waiting copy. Never fold
  // arbitrary model output, router decisions, tool feedback or error text.
  const genericWait=agent.active===true&&agent.status==='thinking'&&typeof agent.model==='string'&&agent.model.length>0&&agent.message===`${agent.model} 正在读取当前观察并选择下一步。`;
  $('#agent-message').textContent=genericWait?'等待模型响应':agent.message;
  $('#agent-message').title=genericWait?agent.message:'';
  if(genericWait)$('#agent-message').setAttribute('aria-label',agent.message);else $('#agent-message').removeAttribute('aria-label');
  const roundLimit=Object.hasOwn(agent,'max_rounds')?agent.max_rounds:agentConfig?.max_rounds;
  const autonomous=agent.harness_mode==='autonomous',unit=autonomous?'次工具交互':'轮';
  $('#agent-round').textContent=roundLimit==null?`${agent.round} ${unit} / 不限次数`:`${agent.round} / ${roundLimit} ${unit}`;
  $('#agent-contract-text').textContent=agentContractText(state.backend,agent.harness_mode);
  renderAutonomyActivity($('#agent-autonomy-activity'),agent);
  renderRunTimer($('#agent-run-time'),agent);
  renderRunVideo($('#agent-video'),agent.run_id,agent.video,agent.video_views);
  document.querySelectorAll('[data-stage]').forEach(el=>el.classList.toggle('active',el.dataset.stage===agent.status));
  const action=agent.action;$('#agent-action').hidden=!action;
  if(action){const vector=Array.isArray(action.action),native=vector||typeof action.action==='string';$('#agent-action dl').hidden=native;
    $('#agent-action .section-caption').textContent=vector?'下一步整机原生动作':native?'下一步原生环境动作':'下一步绝对末端位姿 / WORLD';
    if(!native){$('#action-position').textContent=action.position_m.map(x=>x.toFixed(4)).join(' / ');$('#action-quaternion').textContent=action.quaternion_wxyz.map(x=>x.toFixed(3)).join(' / ');$('#action-gripper').textContent=`张开 ${(action.gripper_open*100).toFixed(0)}% / ${action.duration_s.toFixed(1)} s`;}
    $('#action-explanation').textContent=vector?`${action.action.map((value,index)=>`${state.action_space?.names?.[index]||index}: ${value.toFixed(4)}`).join(' / ')}\n执行 ${action.steps} 个控制周期\n${action.explanation}`:native?`${action.action}\n${action.explanation}`:action.explanation;}
  renderRoundTimeline($('#agent-history'),agent);
  if(state.policy?.active||(state.policy?.observation_id!=null&&state.policy.observation_id!==renderAgent._lastPolicyObservationId)){
    renderAgent._lastPolicyObservationId=state.policy?.observation_id??null;
    renderAgent._preferAgentObservation=false;
  }
  const sourceName=state.policy?.active||(!renderAgent._preferAgentObservation&&$('#policy-tab').getAttribute('aria-selected')==='true'&&state.policy?.observation_time!=null)?'policy':'agent';
  const source=state[sourceName],observationKey=`${state.session_id}:${state.backend?.engine_id}:${sourceName}:${source?.observation_id}:${source?.observation_robot}`;
  if(observationKey!==lastObservation||source?.observation_robot!==state.model){
    lastObservation=observationKey;const valid=source?.observation_time!=null&&source.observation_robot===state.model;
    $('#observation-time').textContent=valid?`${['text','discrete'].includes(state.backend?.action_mode)?`第 ${source.observation_time} 步`:`t = ${source.observation_time.toFixed(3)} s`} / 第 ${source.observation_id} 次采集`:'尚未采集当前环境';
    const mode=state.backend?.action_mode;
    const names=source?.observation_cameras?.length?source.observation_cameras:(Array.isArray(state.observation_cameras)?state.observation_cameras:mode==='text'?[]:mode==='discrete'?['front']:['front','side','wrist']);
    $('#camera-title').textContent=`Agent 的原生相机观察 / ${names.length} 路`;
    $('#camera-description').textContent=mode==='discrete'?'发送当前 Unity 原生相机图像与公开环境观察。':'每轮发送同一物理时刻的原生相机图像与机械臂状态。相机名称保留所属位置，画面在下一轮观察时更新。';
    $('#camera-panel').hidden=mode==='text';renderObservationCameras(names,sourceName,source,valid);
  }
}
function disconnected(message,{serviceReachable=false}={}){
  const status=serviceReachable?'仿真环境未就绪':'仿真服务未连接';
  connected=false;state={...state,ready:false};$('#connection').textContent=status;$('#scene-error').hidden=false;$('#scene-error').replaceChildren();
  $('#scene-error').dataset.viewState=serviceReachable&&!state.error?'loading':'error';
  $('.viewport-panel').hidden=false;
  const title=document.createElement('strong');title.textContent=status;const detail=document.createElement('p');detail.textContent=message;
  const help=document.createElement('p');help.textContent=serviceReachable?'仿真服务仍在线。可在左侧“仿真环境”中点击“重新加载环境”，或选择其他已安装环境。':'请启动项目中的仿真服务，再点击下方按钮重新连接。';const retry=document.createElement('button');retry.textContent=serviceReachable?'刷新环境状态':'重新连接';retry.className='secondary';retry.addEventListener('click',()=>{poll();});$('#scene-error').append(title,detail,help,retry);
  mainViewer.suspend();delete $('#scene-error').dataset.frameMessage;viewerNotice.hidden=true;$('#robot-status').textContent=serviceReachable?'未就绪':'离线';$('#scene-status').textContent=serviceReachable?'引擎未就绪':'引擎离线';$('#status-dot').classList.remove('running');enableControls();
  renderResearch(state);renderRsi(state);renderHarnessPAI(state);renderMultiarm(state,{disabled:true});renderEnvironment(state);renderSimulator(state);renderBenchmarks(state);renderBehavior(state);renderStudio(state);
}
let pollPromise=null,lastPollAt=0,lastPollError='';
function connectionUnconfirmed(info,{renderOnly=false}={}){
  connected=false;setConnectionPhase(info.phase);lastPollError=info.error;
  const authenticated=!['unauthorized','forbidden'].includes(info.phase);
  const status={uncertain:'状态未确认',offline:info.lastConfirmedAt===null?'状态读取失败':'连接持续异常',
    timeout:'状态读取超时，正在重新确认',unauthorized:'登录已失效',forbidden:'无访问权限',render_error:'界面更新失败'}[info.phase];
  if(!authenticated){
    mainViewer.suspend({forget:true});lastObservation=-1;
    for(const image of document.querySelectorAll('.camera-grid img, #camera-viewer img')){image.hidden=true;image.removeAttribute('src');}
    const cameraViewer=$('#camera-viewer');if(cameraViewer?.open)cameraViewer.close();
  }
  // Feed existing control locks a view of unavailable state; retain the actual
  // last response and experiment/record identities without pretending ready=false came from the server.
  if(!renderOnly){
    enableControls();
    const locked={...state,ready:false};
    renderResearch(locked);renderRsi(locked);renderHarnessPAI(locked);renderMultiarm(locked,{disabled:true});
    renderEnvironment(locked);renderSimulator(locked);renderBenchmarks(locked);renderBehavior(locked);
  }
  const badge=$('#connection');badge.replaceChildren(document.createElement('i'),document.createTextNode(status));
  badge.dataset.ready='false';badge.dataset.switching='false';badge.dataset.connection=info.phase;
  for(const id of ['#fps','#tieract-fps']){const node=$(id);if(node){node.textContent='— FPS';node.title='尚未确认当前帧率';}}
  $('#sim-time').title=info.phase==='timeout'?'状态读取超过 10 秒，请显式重试。':'最近确认的仿真时间；当前状态未确认';
  $('#robot-status').textContent=info.phase==='timeout'?'状态读取超时':'状态未确认';$('#scene-status').textContent=status;$('#status-dot').classList.remove('running');
  const retainedFrame=authenticated&&mainViewer.status().visible;
  viewerNotice.hidden=false;viewerReason.textContent=`${status}：${info.error}${retainedFrame?' / 保留最近画面与数据':''}`;
  viewerRetry.textContent=info.phase==='unauthorized'?'重新登录':'刷新状态';
  const placeholder=$('#scene-error');
  placeholder.dataset.viewState='error';delete placeholder.dataset.frameMessage;
  placeholder.hidden=retainedFrame;
  if(!placeholder.hidden){
    const title=document.createElement('strong'),detail=document.createElement('p'),retry=document.createElement('button');
    title.textContent=status;detail.textContent=info.error;retry.type='button';retry.className='secondary';
    retry.textContent=info.phase==='unauthorized'?'重新登录':'重新连接';
    retry.addEventListener('click',()=>info.phase==='unauthorized'?location.assign('/login'):poll());
    placeholder.replaceChildren(title,detail,retry);
  }
}
const statePoller=createStatePoller({
  read:options=>{lastPollAt=Date.now();return fetch('/api/state',options);},
  hidden:()=>document.hidden===true,canPoll:()=>!busy||isSimulationLoading(),
  onState:next=>{
    state=next;connected=next.ready;globalThis.__TIERACT_FEATURES__=next.features||null;if(document.body)document.body.dataset.ready='true';setConnectionPhase('confirmed');
    if(typeof ensureLab==='function'&&next?.lab?.job_id&&['queued','loading','running','cancelling'].includes(next.lab.status))void ensureLab();
    $('#connection').dataset.connection='confirmed';$('#sim-time').title='';
    for(const id of ['#fps','#tieract-fps']){const node=$(id);if(node)node.title='';}
    viewerRetry.textContent='重连画面';renderLoadingProgress(next);
    if(!next.ready){
      renderSimulator(next);
      if(next.model&&next.task&&next.actuators){renderAgent();renderResearch(next);renderRsi(next);renderHarnessPAI(next);renderRepair(next);}
      lastPollError=next.error||'环境仍在初始化，请等待完成。';
      disconnected(lastPollError,{serviceReachable:true});return;
    }
    mainViewer.update(next);renderState();lastPollError='';
  },
  onUnavailable:info=>connectionUnconfirmed(info),
  onDiagnostic:detail=>globalThis.dispatchEvent?.(new CustomEvent('tieract:state-read',{detail})),
  onRenderError:info=>connectionUnconfirmed(info,{renderOnly:true}),
});
function poll(){
  if(pollPromise)return pollPromise;
  pollPromise=pollState().finally(()=>{pollPromise=null;});return pollPromise;
}
async function pollState(){return statePoller.poll();}

document.querySelectorAll('[data-model]').forEach(el=>el.addEventListener('click',()=>{if(state?.model!==el.dataset.model)operate({action:'load',model:el.dataset.model});}));
document.querySelectorAll('.sim-action').forEach(el=>el.addEventListener('click',()=>operate({action:el.dataset.action})));
$('#reset').addEventListener('click',()=>operate({action:'reset'}));$('#pause').addEventListener('click',()=>operate({action:'pause',value:!state.paused}));$('#step').addEventListener('click',()=>operate({action:'step'}));$('#stop').addEventListener('click',()=>operate({action:'stop'}));
$('#speed').addEventListener('change',e=>operate({action:'speed',value:Number(e.target.value)}));$('#gravity').addEventListener('change',e=>operate({action:'gravity',value:e.target.checked}));
for(const name of ['contacts','joints','collision'])$(`#show-${name}`).addEventListener('change',e=>operate({action:'flags',flags:{[name]:e.target.checked}}));
$('#view-reset').addEventListener('click',()=>{const preset=viewPresets(state)[0];if(preset)operate({action:'view',view:preset.id});});
$('#gripper-open').addEventListener('click',()=>operate({action:'instruction',text:'张开夹爪'}));$('#gripper-close').addEventListener('click',()=>operate({action:'instruction',text:'闭合夹爪'}));
function selectTab(name){for(const item of ['joints','agent','policy']){$(`#${item}-tab`).setAttribute('aria-selected',String(item===name));$(`#${item}-tab`).classList.toggle('selected',item===name);$(`#${item}-panel`).hidden=item!==name;}}
$('#joints-tab').addEventListener('click',()=>selectTab('joints'));$('#agent-tab').addEventListener('click',()=>selectTab('agent'));
async function submit(event,oneRound=false){
  event?.preventDefault();if(!connected||busy||state?.resource_wait?.status==='waiting'||state?.workspace?.queue?.status==='waiting')return;
  const text=$('#command').value.trim();if(!text){toast('请输入一个任务。');return;}
  const maxEnvironmentSteps=Number($('#agent-environment-steps').value),maxSimTime=Number($('#agent-sim-budget').value);
  if(!['text','discrete'].includes(state?.backend?.action_mode)&&(!Number.isFinite(maxSimTime)||maxSimTime<1)){toast('仿真预算须为不小于 1 的有限秒数。');return;}
  if(['text','discrete'].includes(state?.backend?.action_mode)&&(!Number.isInteger(maxEnvironmentSteps)||maxEnvironmentSteps<1||maxEnvironmentSteps>10000)){toast('环境动作预算须为 1–10000 的整数。');return;}
  const actionTimeout=Number($('#agent-action-timeout').value),actionStall=Number($('#agent-action-stall').value);
  if(![actionTimeout,actionStall].every(x=>Number.isFinite(x)&&x>=1)){toast('动作执行保护须为不小于 1 的有限秒数。');return;}
  busy=true;enableControls();
  try{await agentApi('start',{task:text,one_round:oneRound,record_video:$('#agent-record-video').checked,action_timeout_s:actionTimeout,action_stall_timeout_s:actionStall,...(['text','discrete'].includes(state?.backend?.action_mode)?{max_environment_steps:maxEnvironmentSteps}:{max_sim_time_s:maxSimTime})});await poll();}
  catch(error){toast(error.message);}
  finally{busy=false;enableControls();}
}
$('#command-form').addEventListener('submit',submit);$('#command').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();submit();}});
$('#help').addEventListener('click',()=>document.querySelector('[data-page="manual"]').click());$('#close-help').addEventListener('click',()=>$('#help-dialog').close());
$('#agent-one-round').addEventListener('click',()=>submit(null,true));
$('#example-task').addEventListener('click',()=>{setTaskDraft($('#command'),state?.evaluation?.instruction||'');$('#command').focus();});
$('#agent-stop').addEventListener('click',async()=>{try{await agentApi('stop',{});await poll();}catch(error){toast(error.message);}});
$('#capture-observation').addEventListener('click',async()=>{busy=true;enableControls();try{await agentApi('observe',{});renderAgent._preferAgentObservation=true;await poll();}catch(error){toast(error.message);}finally{busy=false;enableControls();}});
function updateConfigSummary(){
  if(!agentConfig)return;
  const autonomous=agentConfig.harness_mode==='autonomous',routed=agentConfig.router?.enabled;
  const targets=routed?agentConfig.router.targets.filter(t=>t.weight>0):[],total=targets.reduce((sum,t)=>sum+t.weight,0);
  $('#agent-model-name').textContent=routed?routerStrategyLabel(agentConfig.router.strategy)+' / '+targets.map(t=>t.model).join(' / '):(agentConfig.model&&agentConfig.model.trim()||'未选择可用模型');
  const weights=routed&&(!agentConfig.router.strategy||agentConfig.router.strategy==='weighted')
    ? ' / '+targets.map(t=>(100*t.weight/total).toFixed(1)+'%').join(' / ') : '';
  $('#agent-provider-name').textContent='模型连接：'+(routed?targets.length+' 路独立 API'+weights:(providerNames[agentConfig.provider]||'未选择'));
  $('#agent-harness-name').textContent='Harness：'+(agentConfig.harness&&harnessNames[agentConfig.harness]?harnessNames[agentConfig.harness]+' / '+harnessModeNames[agentConfig.harness_mode||'action']+(agentConfig.autonomy_actor_enabled?' / Hybrid actor':'') :'未选择');
  $('#agent-run-budget').textContent=(agentConfig.max_rounds==null?'不限制'+(autonomous?'交互次数':'轮数'):`最多 ${agentConfig.max_rounds} ${autonomous?'次工具交互':'轮'}`)+(autonomous?` / 会话 ${agentConfig.autonomy_timeout_s??900} 秒`:'');
  $('#agent-one-round').title=autonomous?'自主模式通过“开始接管”持续执行，可随时停止。':'仅执行一轮动作决策';if(autonomous)$('#agent-one-round').disabled=true;
}
let workbenchCatalogRef=null,workbenchPicker=null;
const routerEditor=createRouterEditor($('#probability-router-editor'),()=>providerFields(),
  router=>agentApi('test-connection',connectionProbePayload(router),{signal:AbortSignal.timeout(45000)}),
  router=>agentApi('router-capabilities',connectionProbePayload(router),{signal:AbortSignal.timeout(22000)}));
const autonomyToolEditor=createAutonomyToolEditor($('#config-autonomy-tools'),$('#add-autonomy-tool'),document);
let capabilityGeneration=0,capabilityTimer=null,capabilityLoading=false,connectionTesting=false;
const connectionEpoch=createDiagnosticEpoch();
let connectionEvidence={status:'unknown',label:'推理连接未验证'};
function updateConnectionEvidence(value){
  connectionEvidence=value;
  const access=$('#model-connection-status');
  if(access){access.textContent=value.label;access.dataset.status=value.status;}
}
function invalidateConnectionEvidence(){
  connectionEpoch.invalidate();updateConnectionEvidence({status:'unknown',label:'推理连接未验证'});
  routerEditor.invalidateValidation();
  $('#connection-validation').hidden=true;
}
function catalogReasoning(previous){
  const entry=workbenchPicker?.current();
  const metadata=entry?.model.capability_evidence;
  const evidence=metadata?.result||metadata?.evidence||metadata||{levels:null,source:'unknown',message:'请在模型 API 读取模型能力。'};
  const connection={provider:$('#config-provider').value,model:$('#config-model').value.trim(),base_url:$('#config-base-url').value.trim()};
  renderModelCapabilities(evidence,previous,documentedReasoning(connection,evidence));
  const checked=entry?.model.check;
  updateConnectionEvidence(checked?.inference_verified===true?{status:'verified',label:'模型 API 已验证'}
    :checked?.status==='error'?{status:'error',label:'模型 API 检查失败'}:{status:'unknown',label:'可在模型 API 检查连接'});
}
function setupWorkbenchDirectory(){
  const mount=$('#workbench-model-directory');
  if(!mount)return;
  if(!workbenchPicker){
    workbenchPicker=createCatalogModelPicker({
      mount,selected:workbenchCatalogRef,unboundLabel:'选择目录模型或使用旧版连接',
      onSelect(entry){
        workbenchCatalogRef=entry?.reference??null;
        $('#config-api-key').value='';
        invalidateConnectionEvidence();
        if(entry){
          const {model,provider}=entry;
          $('#config-provider').value=provider.provider;
          $('#config-base-url').value=provider.base_url;
          $('#config-model').value=model.model;
          $('#config-output-tokens').value=model.max_output_tokens??16384;
          $('#config-timeout').value=model.timeout_s??120;
          $('#config-deepseek-thinking').value=model.deepseek_thinking??'enabled';
          refreshModelCapabilities(model.reasoning??null);
        }else{
          const legacy=$('#workbench-legacy-model');
          if(legacy)legacy.open=true;
          refreshModelCapabilities(null);
        }
        providerFields();
      },
    });
    workbenchPicker.root.addEventListener('catalog:loaded',()=>{
      if(managedCatalogRef(workbenchCatalogRef))catalogReasoning(selectedReasoning());
    });
  }else workbenchPicker.sync(workbenchCatalogRef);
  void workbenchPicker.load();
}
function selectedReasoning(){return $('#config-reasoning').value==='__manual'?$('#config-custom-reasoning').value.trim()||null:$('#config-reasoning').value||null;}
function reasoningFields(){
  const manual=$('#config-reasoning').value==='__manual';$('#custom-reasoning-field').hidden=!manual;
  const disabled=$('#config-reasoning').disabled;$('#config-custom-reasoning').disabled=disabled||!manual;$('#config-custom-reasoning').required=manual&&!disabled;
}
// Capability presentation only; raw failure details stay visible and selectable.
function renderCapabilityStatus(capability,source,previous,known,profile=null){
  const help=$('#model-capability-help');
  help.replaceChildren();
  const line=document.createElement('span');line.className='capability-status-line';
  const status=document.createElement('span');status.textContent=profile?'已查到官方推理档位':capability.verified?'能力已记录':'推理强度待确认';status.dataset.status=profile||capability.verified?'recorded':'unknown';
  const access=document.createElement('span');access.id='model-connection-status';access.textContent=connectionEvidence.label;access.dataset.status=connectionEvidence.status;line.append(status,access);help.append(line);
  const details=document.createElement('details');details.className='capability-details';
  const summary=document.createElement('summary');summary.textContent=profile||capability.verified?'能力来源':'原因与来源';details.append(summary);help.append(details);
  for(const [className,value] of [
    ['capability-source',`来源：${profile?'百炼官方文档':source}`],
    ['capability-detail',profile||!capability.verified||capability.metadata_status&&capability.metadata_status!=='read'
      ?diagnosticMessage(capabilityReadNote(capability)):''],
  ])if(value){const detail=document.createElement('span');detail.className=className;detail.textContent=value;details.append(detail);}
  if(previous&&!known&&(capability.levels!=null||profile)){const warning=document.createElement('span');warning.className='capability-detail';warning.textContent=`当前配置 ${previous} 未列在该模型的可选档位中，可重新选择。`;help.append(warning);}
  const setting=capabilitySettingText(capability,profile);
  if(setting){const line=document.createElement('span');line.className='capability-detail';line.textContent=setting;details.append(line);}
  const citation=reasoningSourceLink(capability,profile);
  if(citation){const link=document.createElement('a');link.href=citation.url;link.target='_blank';link.rel='noopener noreferrer';link.textContent=citation.label;details.append(link);}
  else if(!capability.verified){const note=document.createElement('span');note.className='capability-detail';note.textContent='能力清单与连接验证分开检查。未声明推理强度时，可保留服务默认值。';details.append(note);}
  help.title=[profile?capabilityReadNote(capability):capability.message,profile?.url||capability.source_url].filter(Boolean).join('\n');
}
function renderModelCapabilities(capability,previous,profile=null){
  const select=$('#config-reasoning');select.replaceChildren();
  const add=(value,label)=>{const option=document.createElement('option');option.value=value;option.textContent=label;select.append(option);};
  const levels=capability.levels??profile?.levels??[],defaultLevel=capability.default_level??profile?.defaultLevel;
  add('',defaultLevel?`服务默认（${defaultLevel}）`:'服务默认');
  for(const level of levels)add(level,level);
  const manual=capability.levels==null&&!profile&&!['toggle','none','fixed'].includes(capability.reasoning_control);
  if(manual)add('__manual','手动填写 / 能力尚未确认');
  const known=levels.includes(previous);
  if(previous&&known)select.value=previous;
  else if(previous&&manual){select.value='__manual';$('#config-custom-reasoning').value=previous;}
  else if(previous){add(previous,'沿用当前值（'+previous+'）');select.value=previous;}
  else select.value='';
  const source={codex_models_cache:'本机 Codex 模型目录',service_metadata:'服务模型元数据',deepseek_models_api:'DeepSeek 模型目录',anthropic_models_api:'Claude 模型目录',official_docs_2026_10_22:'官方型号说明',official_docs:'官方型号说明',unavailable:'尚未确认',unknown:'尚未确认'}[String(capability.source).replaceAll('-','_')]||(reasoningSourceLink(capability,profile)?'官方型号说明':'模型服务');
  renderCapabilityStatus(capability,source,previous,known,profile);
  providerFields();
}
async function refreshModelCapabilities(previous=selectedReasoning()){
  clearTimeout(capabilityTimer);const generation=++capabilityGeneration,model=$('#config-model').value.trim();
  if(managedCatalogRef(workbenchCatalogRef)){capabilityLoading=false;catalogReasoning(previous);return;}
  if(!model){capabilityLoading=false;$('#refresh-model-capabilities').disabled=false;renderModelCapabilities({levels:null,source:'unknown',message:'请先填写模型 ID。'},null);return;}
  capabilityLoading=true;$('#refresh-model-capabilities').disabled=true;providerFields();$('#model-capability-help').textContent='正在读取能力…';
  const connection={provider:$('#config-provider').value,model,base_url:$('#config-base-url').value.trim()};
  try{const capability=await agentApi('model-capabilities',{...connection,api_key:$('#config-api-key').value},{signal:AbortSignal.timeout(22000)});if(generation===capabilityGeneration)renderModelCapabilities(capability,previous,documentedReasoning(connection,capability));}
  catch(error){if(generation===capabilityGeneration)renderModelCapabilities({levels:null,source:'unknown',message:`读取失败：${error.message}。可使用服务默认，或按服务文档手动填写。`},previous);}
  finally{if(generation===capabilityGeneration){capabilityLoading=false;$('#refresh-model-capabilities').disabled=false;providerFields();}}
}
function scheduleModelCapabilities(){clearTimeout(capabilityTimer);capabilityGeneration++;capabilityLoading=true;$('#refresh-model-capabilities').disabled=true;providerFields();capabilityTimer=setTimeout(()=>refreshModelCapabilities(),450);}
function providerFields(){
  const provider=$('#config-provider').value,harness=$('#config-harness').value||effectiveHarness({provider}),external=harness==='http';
  const autonomous=$('#config-harness-mode').value==='autonomous';
  const modeLocked=!!state?.agent?.active,linked=!!managedCatalogRef(workbenchCatalogRef);
  $('#config-harness-mode').disabled=modeLocked;
  const mismatch=routerEditor.enabled()?'':harnessModeError(harness,$('#config-harness-mode').value)||harnessCompatibility(harness,provider)||harnessReasoningError(harness,selectedReasoning(),{provider,baseUrl:$('#config-base-url').value,thinking:$('#config-deepseek-thinking').value});
  $('#autonomy-settings').hidden=!autonomous;$('#config-autonomy-timeout').disabled=!autonomous;$('#config-autonomy-policy').disabled=!autonomous;autonomyToolEditor.setDisabled(!autonomous);
  const hybridAvailable=autonomous&&harness==='uni_robot_agent';
  $('#hybrid-actor-settings').hidden=!hybridAvailable;
  $('#config-actor-enabled').disabled=!hybridAvailable;
  $('#config-uni-mode').disabled=!hybridAvailable;
  $('#config-uni-mode').value=$('#config-actor-enabled').checked?'hybrid':'direct';
  $('#config-uni-profile').textContent=($('#config-actor-enabled').checked?'Hybrid 允许调用 actor_act；是否实际调用以运行轨迹为准。':'Direct 通过机器人工具执行动作，不启用 actor_act。')+(routerEditor.enabled()?' 当前启用 Router，属于多模型扩展。':'');
  const actorEnabled=hybridAvailable&&$('#config-actor-enabled').checked;
  $('#config-actor-fields').hidden=!actorEnabled;
  $('#config-actor-fields').querySelectorAll('input').forEach(input=>input.disabled=!actorEnabled);
  $('#config-actor-binding').disabled=!actorEnabled;
  $('#config-actor-model').disabled=!actorEnabled||!!$('#config-actor-url').value.trim();
  $('#config-actor-sha').disabled=!actorEnabled||!$('#config-actor-url').value.trim();
  $('#config-actor-help').textContent=actorEnabled?(provider==='codex'&&!routerEditor.enabled()
    ?'Codex 本机登录不提供 Reviewer 所需的 Responses 密钥；可关闭 Reviewer，或改用 API / Router。'
    :'actor_act 使用官方 actor.v3、HybridRunner 与 Reviewer；本地模型来自已安装检查点，外部服务按所选 checkpoint 校验。')
    :'启用后可在自主工具编排中调用 actor_act；本地模式复用已安装的 RoboDojo π0.5 检查点。';
  $('#harness-mode-help').textContent=autonomous?'由所选 Harness 保持一个连续 Agent 会话，自主规划并调用明确配置的机器人、视觉与策略工具。可随时停止，任务成功由环境评价器确认。':'每轮只请求一个结构化动作；观察、执行与下一轮调用由工作台组织，可使用“仅执行一轮”。';
  if(modeLocked)$('#harness-mode-help').textContent+=' 当前实验尚未结束，运行模式已锁定；可修改同模式的 Harness、模型与 API 配置，切换模式请先停止实验。';
  $('#config-rounds-label').textContent=autonomous?'最多工具交互次数':'连续任务最多轮数';
  $('#config-rounds-help').textContent=autonomous?'留空或 0 表示不限制工具交互次数；观察、规划、视觉 / 策略调用、动作与核验均占一次。会话时限、手动停止及环境验收仍生效，模型内部推理轮数单独记录。':'轮数留空或填 0 时不按轮数停止，也可填写任意正整数。手动停止、环境验收通过、错误和仿真时间预算仍生效。';
  let routerError='';try{routerError=routerConfigError(routerEditor.read(),harness,$('#config-harness-mode').value);}catch(error){if(routerEditor.enabled())routerError=error.message;}
  $('#harness-compatibility').textContent=routerError||mismatch;$('#harness-compatibility').hidden=!(routerError||mismatch);
  $('#apply-agent-config').disabled=!!(routerError||mismatch)||(capabilityLoading&&!routerEditor.enabled());
  $('#harness-http-fields').hidden=!external;
  $('#harness-http-fields').querySelectorAll('input').forEach(input=>input.disabled=!external);
  $('#config-forward-model-key').disabled=!external||provider==='custom'||linked;
  if(!external||provider==='custom'||linked)$('#config-forward-model-key').checked=false;
  $('#config-harness-url').required=external;
  $('#harness-help').textContent={
    workbench:'工作台组织观察、模型请求、动作执行与反馈。模型 API 直接由本机后端调用。',
    codex_cli:'每轮通过 Codex CLI 的临时只读会话生成结构化动作，禁用 shell、插件和多代理工具。物理执行、停止与成功验收仍由工作台管理。',
    claude_code:'调用官方 Claude Code CLI 的 bare 模式，使用三路图像及结构化输出；不加载个人工具、插件或订阅登录。每次返回一个动作，内部结构化输出可能包含多次模型请求，CLI 汇总用量单独记录。',
    dsh:'调用 DeepSeek 官方 Harness 的 SDK Agent，支持图像及独立模型 API。使用隔离配置，不启用本机文件、终端或其他外部工具；动作执行与任务验收由工作台管理。',
    uni_robot_agent:'加载官方 Toolkit、ParallelToolExecutor 与运行提示，接入 TierAct 相机、机器人和已配置的视觉 / VLA 工具。动作以后台任务返回，可查询队列、等待结果。规划器按模型接口使用 Codex 或 Claude Code；本适配不等同于论文全套实验。',
    strands:'使用官方 Strands Agent 运行规划与工具闭环，通过 MCP 共用当前仿真及已配置的视觉 / VLA 工具。支持独立 API 或兼容路由服务，按模型请求记录用量和耗时。',
    http:'外部 harness 接收 embodied-agent-v1 请求，可在一次请求内编排自己的工具与模型，返回一个符合当前环境契约的动作。物理执行与任务验收仍由工作台管理。'
  }[harness];
  if(autonomous&&['codex_cli','claude_code','dsh'].includes(harness))$('#harness-help').textContent=`${harnessNames[harness]} 运行持续会话，仅开放本次配置的机器人 MCP 工具；不加载个人文件工具、终端或插件。模型连接继续在下方独立配置。`;
  $('#harness-forward-help').textContent=$('#config-forward-model-key').checked?`执行实验时，模型 API Key 将随请求发送到 ${$('#config-harness-url').value||'所填 harness 地址'}；harness 鉴权使用另一份密钥。`:'默认只发送模型协议、地址、名称和推理参数；模型密钥由 harness 服务自行配置。';
  let deepseek=false;
  try{deepseek=provider==='compatible'&&new URL($('#config-base-url').value).hostname==='api.deepseek.com';}catch{}
  const managed=['codex','custom'].includes(provider),cli=harness==='codex_cli'||harness==='uni_robot_agent'&&provider!=='anthropic';
  $('#api-config-fields').hidden=managed||linked;
  $('#api-budget-fields').hidden=cli;
  $('#api-config-fields').querySelectorAll('input').forEach(input=>input.disabled=managed||linked);
  $('#config-output-tokens').disabled=cli;
  $('#output-budget-help').hidden=cli;
  $('#deepseek-thinking-field').hidden=!deepseek;
  $('#config-deepseek-thinking').disabled=false;
  $('#reasoning-field').hidden=false;
  $('#config-reasoning').disabled=capabilityLoading||(deepseek&&$('#config-deepseek-thinking').value==='disabled');
  reasoningFields();
  $('#provider-help').textContent=provider==='codex'?(agentConfig?.codex_login?.message||'Codex 登录状态尚未检查。'):provider==='custom'?'模型连接由外部 Harness 管理。':(workspaceSession()?.role==='guest'?'密钥仅保存在当前工作区。':'密钥仅存服务内存，重启需重填。');
  if(deepseek)$('#provider-help').textContent=(workspaceSession()?.role==='guest'?'密钥仅保存在当前工作区。':'密钥仅存服务内存，重启需重填。');
  else if(provider==='compatible')$('#provider-help').textContent=(workspaceSession()?.role==='guest'?'接口须支持多图与 JSON 输出。':'服务须支持多图与 JSON 输出；密钥仅存内存。');
  $('#workbench-model-directory')?.toggleAttribute('data-bound',linked);
  $('#config-provider').disabled=routerEditor.enabled()||linked;
  $('#config-model').disabled=routerEditor.enabled()||linked;
  const legacy=$('#workbench-legacy-model');
  if(legacy)legacy.hidden=linked;
  $('#refresh-model-capabilities').disabled=routerEditor.enabled()||linked||capabilityLoading;
  $('#validate-agent-connection').disabled=routerEditor.enabled()||linked||connectionTesting;
  $('#model-capability-help').hidden=routerEditor.enabled();
  if(routerEditor.enabled()){
    for(const id of ['#config-base-url','#config-api-key','#config-reasoning','#config-custom-reasoning','#config-output-tokens','#config-timeout','#config-deepseek-thinking'])$(id).disabled=true;
    $('#provider-help').textContent='';
  }else $('#config-timeout').disabled=false;
}
$('#config-base-url').addEventListener('input',()=>{providerFields();scheduleModelCapabilities();});
$('#config-harness').addEventListener('change',providerFields);
$('#config-harness-mode').addEventListener('change',providerFields);
$('#config-actor-enabled').addEventListener('change',providerFields);
$('#config-uni-mode').addEventListener('change',()=>{$('#config-actor-enabled').checked=$('#config-uni-mode').value==='hybrid';if($('#config-uni-mode').value==='direct')$('#config-autonomy-policy').value='';providerFields();});
$('#config-actor-url').addEventListener('input',providerFields);
$('#config-harness-url').addEventListener('input',()=>{$('#config-forward-model-key').checked=false;providerFields();});
$('#config-forward-model-key').addEventListener('change',providerFields);
$('#config-model').addEventListener('input',scheduleModelCapabilities);
$('#config-api-key').addEventListener('change',scheduleModelCapabilities);
$('#config-api-key').addEventListener('input',()=>{clearTimeout(capabilityTimer);capabilityGeneration++;capabilityLoading=false;renderModelCapabilities({levels:null,source:'unknown',message:'密钥已更新，请重新读取当前服务的模型能力。'},selectedReasoning());});
$('#config-reasoning').addEventListener('change',providerFields);
$('#config-custom-reasoning').addEventListener('input',providerFields);
$('#refresh-model-capabilities').addEventListener('click',()=>refreshModelCapabilities());
$('#config-deepseek-thinking').addEventListener('change',providerFields);
$('#config-provider').addEventListener('change',()=>{const provider=$('#config-provider').value,current=$('#config-base-url').value;const defaults=['https://api.openai.com/v1','https://api.anthropic.com','https://api.deepseek.com'];if(!current||defaults.includes(current))$('#config-base-url').value=provider==='anthropic'?'https://api.anthropic.com':provider==='compatible'?'https://api.deepseek.com':'https://api.openai.com/v1';$('#config-api-key').value='';$('#config-model').placeholder=provider==='custom'?'填写服务约定的模型标识':'填写服务实际提供的模型 ID';providerFields();refreshModelCapabilities(null);});
$('#agent-settings').addEventListener('click',async()=>{try{
  invalidateConnectionEvidence();
  agentConfig=await agentApi('config');const c=agentConfig;
  workbenchCatalogRef=managedCatalogRef(c.catalog_ref);routerEditor.load(c.router);
  $('#config-harness-mode').value=c.harness_mode||'action';$('#config-autonomy-timeout').value=c.autonomy_timeout_s??900;$('#config-autonomy-policy').value=c.autonomy_policy_kind||'';autonomyToolEditor.load(c.autonomy_tools||[]);
  $('#config-actor-enabled').checked=c.autonomy_actor_enabled===true;
  $('#config-uni-context-max').value=c.uni_context?.max_estimated_input_tokens??131072;
  $('#config-uni-context-target').value=c.uni_context?.target_estimated_input_tokens??98304;
  $('#config-actor-model').value=c.autonomy_actor_model||'robodojo-pi05-community';
  $('#config-actor-url').value=c.autonomy_actor_url||'';
  $('#config-actor-sha').value=c.autonomy_actor_checkpoint_sha256||'';
  $('#config-actor-binding').value=c.autonomy_actor_binding||'robodojo_x5_joint';
  $('#config-actor-review').checked=c.autonomy_actor_review!==false;
  $('#config-harness').value=c.harness||'';$('#config-harness-url').value=c.harness_url||(c.provider==='custom'?c.base_url:'http://127.0.0.1:8020/agent');
  $('#config-harness-api-key').value='';$('#config-harness-api-key').placeholder=c.has_harness_api_key||(!c.harness&&c.provider==='custom'&&c.has_api_key)?'当前 harness 已有密钥，留空保留':'本机接口可不填；远程接口使用独立密钥';
  $('#config-forward-model-key').checked=c.forward_model_key===true;
  $('#config-provider').value=c.provider;$('#config-model').value=c.model;$('#config-base-url').value=c.base_url;
  $('#config-deepseek-thinking').value=c.deepseek_thinking??'enabled';$('#config-output-tokens').value=c.max_output_tokens??16384;
  $('#config-rounds').value=c.max_rounds??'';$('#config-timeout').value=c.timeout_s;$('#config-api-key').value='';
  $('#config-api-key').placeholder=c.has_api_key?'当前模型地址已有密钥，留空保留':(workspaceSession()?.role==='guest'?'仅保存在当前工作区':'仅保留在本机服务内存中');
  $('#config-error').hidden=true;providerFields();$('#agent-config-dialog').showModal();
  setupWorkbenchDirectory();refreshModelCapabilities(c.reasoning);
}catch(error){toast(error.message);}});
$('#close-agent-config').addEventListener('click',()=>$('#agent-config-dialog').close());
function agentConfigPayload(){
  const rawHarness=$('#config-harness').value,rawProvider=$('#config-provider').value;
  const routed=routerEditor.enabled();
  const provider=rawProvider||null;
  const harness=rawHarness||(routed?'workbench':provider?effectiveHarness({provider}):null);
  const mode=$('#config-harness-mode').value||'action',error=routed||!provider?'':harnessModeError(harness,mode)||harnessCompatibility(harness,provider)||harnessReasoningError(harness,selectedReasoning(),{provider,baseUrl:$('#config-base-url').value,thinking:$('#config-deepseek-thinking').value});if(error)throw new Error(error);
  const router=routerEditor.read();const routerError=routerConfigError(router,harness,mode);if(routerError)throw new Error(routerError);
  const autonomy=mode==='autonomous'?{autonomy_timeout_s:Number($('#config-autonomy-timeout').value),autonomy_policy_kind:$('#config-autonomy-policy').value||null,
    autonomy_actor_enabled:$('#config-actor-enabled').checked&&harness==='uni_robot_agent',
    autonomy_actor_model:$('#config-actor-model').value.trim(),
    autonomy_actor_url:$('#config-actor-url').value.trim(),
    autonomy_actor_checkpoint_sha256:$('#config-actor-sha').value.trim().toLowerCase(),
    autonomy_actor_binding:$('#config-actor-binding').value,
    autonomy_actor_review:$('#config-actor-review').checked,
    autonomy_tools:autonomyToolEditor.read()}:{autonomy_timeout_s:agentConfig?.autonomy_timeout_s??900,autonomy_policy_kind:agentConfig?.autonomy_policy_kind??null,
    autonomy_actor_enabled:false,autonomy_actor_model:agentConfig?.autonomy_actor_model??'robodojo-pi05-community',
    autonomy_actor_url:agentConfig?.autonomy_actor_url??'',autonomy_actor_checkpoint_sha256:agentConfig?.autonomy_actor_checkpoint_sha256??'',
    autonomy_actor_binding:agentConfig?.autonomy_actor_binding??'robodojo_x5_joint',
    autonomy_actor_review:agentConfig?.autonomy_actor_review??true,
    autonomy_tools:(agentConfig?.autonomy_tools||[]).map(({has_api_key,...tool})=>({...tool,api_key:''}))};
  return {harness,provider,model:$('#config-model').value.trim(),base_url:$('#config-base-url').value.trim(),
    catalog_ref:workbenchCatalogRef||null,
    ...(workbenchCatalogRef?{}:{api_key:$('#config-api-key').value}),
    harness_mode:mode,...autonomy,router,uni_context:{...agentConfig?.uni_context,max_estimated_input_tokens:Number($('#config-uni-context-max').value),target_estimated_input_tokens:Number($('#config-uni-context-target').value)},
    harness_url:harness==='http'?$('#config-harness-url').value.trim():'',harness_api_key:harness==='http'?$('#config-harness-api-key').value:'',forward_model_key:harness==='http'&&$('#config-forward-model-key').checked,
    reasoning:selectedReasoning(),reasoning_native:true,deepseek_thinking:$('#config-deepseek-thinking').value,
    max_output_tokens:$('#config-output-tokens').disabled?(agentConfig?.max_output_tokens??16384):Number($('#config-output-tokens').value),max_rounds:Number($('#config-rounds').value)||null,timeout_s:Number($('#config-timeout').value)};
}
function connectionProbePayload(router=routerEditor.read()){
  // A connection check must not depend on unfinished task budgets or tool forms.
  // The backend retains matching workspace keys without saving this draft.
  const routed=Boolean(router?.enabled);
  const rawProvider=$('#config-provider').value||null;
  const rawHarness=$('#config-harness').value||'';
  const provider=routed?null:rawProvider;
  const harness=routed
    ?(['workbench','uni_robot_agent','qwen_code'].includes(rawHarness)?rawHarness:'workbench')
    :(rawHarness==='http'||provider==='custom'?'http':provider==='codex'?'codex_cli':provider?'workbench':null);
  const harnessMode=routed&&['uni_robot_agent','qwen_code'].includes(harness)?'autonomous':'action';
  return {harness,harness_mode:harnessMode,provider,model:routed?'':$('#config-model').value.trim(),
    base_url:routed?'':$('#config-base-url').value.trim(),
    catalog_ref:routed?null:(workbenchCatalogRef||null),
    ...(routed?{api_key:''}:workbenchCatalogRef?{}:{api_key:$('#config-api-key').value}),router,
    harness_url:harness==='http'?$('#config-harness-url').value.trim():'',
    harness_api_key:harness==='http'?$('#config-harness-api-key').value:''};
}
function renderConnectionValidation(result){
  updateConnectionEvidence(renderConnectionResult($('#connection-validation'),result));
}

$('#validate-agent-connection').addEventListener('click',async()=>{
  if(connectionTesting||managedCatalogRef(workbenchCatalogRef))return;
  const button=$('#validate-agent-connection'),label=button.textContent;
  const ticket=connectionEpoch.begin();
  connectionTesting=true;button.disabled=true;button.textContent='验证中…';$('#config-error').hidden=true;
  updateConnectionEvidence({status:'pending',label:'正在验证连接'});
  $('#connection-validation').hidden=false;$('#connection-validation').textContent='正在当前工作区验证模型连接…';
  try{const result=await agentApi('test-connection',connectionProbePayload(),{signal:AbortSignal.timeout(45000)});if(connectionEpoch.current(ticket))renderConnectionValidation(result);}
  catch(error){if(connectionEpoch.current(ticket))renderConnectionValidation({ok:false,summary:error.name==='TimeoutError'?'连接验证超时，请稍后重试。':error.message,checks:[]});}
  finally{connectionTesting=false;button.textContent=label;providerFields();}
});
for(const event of ['input','change'])$('#agent-config-form').addEventListener(event,({target})=>{
  if(['config-provider','config-base-url','config-model','config-api-key','config-harness','config-harness-mode','config-harness-url','config-harness-api-key'].includes(target.id))invalidateConnectionEvidence();
});
$('#agent-config-dialog').addEventListener('close',()=>{invalidateConnectionEvidence();clearTimeout(capabilityTimer);capabilityGeneration++;capabilityLoading=false;});
$('#agent-config-form').addEventListener('submit',async event=>{event.preventDefault();try{
  if(capabilityLoading&&!routerEditor.enabled())throw new Error('模型能力正在读取，请稍候再应用。');
  agentConfig=await agentApi('config',agentConfigPayload());
  $('#config-api-key').value='';$('#config-harness-api-key').value='';autonomyToolEditor.load(agentConfig.autonomy_tools||[]);routerEditor.load(agentConfig.router);updateConfigSummary();$('#agent-config-dialog').close();toast('Harness 与模型配置已应用。');
}catch(error){$('#config-error').textContent=error.message;$('#config-error').hidden=false;}});
agentApi('config').then(config=>{agentConfig=config;updateConfigSummary();}).catch(()=>{});
document.addEventListener('tieract:workbench-router-saved',event=>{
  agentConfig=event.detail;
  if($('#agent-config-dialog').open)routerEditor.load(agentConfig.router);
  updateConfigSummary();
  enableControls();
});
initBenchmarks({toast});
initBehavior({toast});
initManual();
initSkills();
initLab({toast,getState:()=>state});
initResearch({operate,toast,selectTab,getState:()=>state,catalogReady:()=>!catalogLoading&&state?.session_id===catalogSession});
initRsi({operate,toast,selectTab,getState:()=>state,catalogReady:()=>!catalogLoading&&state?.session_id===catalogSession});
initHarnessPAI({toast,getState:()=>state});
initRepair({toast});
initMultiarm({operate});
initEnvironment({execute:async payload=>{if(!connected||busy)throw new Error('工作台正在处理其他操作，请稍后重试。');busy=true;enableControls();try{const result=await api(payload);await poll();return result;}finally{busy=false;enableControls();}}});
initStudio();
installRobotWorkflow($('#robot-harness-workflow'));
initWorkspaceSession();
initLayout({toast});
// Nested page navigation handles both current and legacy deep links.
initSimulators({onOpenBenchmark:()=>document.querySelector('[data-page="benchmarks"]').click(),onChanged:async result=>{
  generation=-1;lastObservation=-1;await poll();
  if(state?.session_id!==result.session_id)await poll();
  if(!connected||state?.session_id!==result.session_id)throw new Error(lastPollError||'新环境的状态尚未同步，请重新连接');
  if(!await reloadWorkspaceCatalog())throw new Error('机器人与场景目录读取失败');
}});
// Camera gestures modify the active engine's camera. There is no client-side 3D simulation.
let cameraPending={dx:0,dy:0,zoom:0,pan_dx:0,pan_dy:0},cameraSending=false;
async function flushCamera(){
  if(state?.resource_wait?.status==='waiting'||state?.workspace?.queue?.status==='waiting'){cameraPending={dx:0,dy:0,zoom:0,pan_dx:0,pan_dy:0};return;}
  if(state?.backend?.capabilities&&!state.backend.capabilities.includes('camera')){cameraPending={dx:0,dy:0,zoom:0,pan_dx:0,pan_dy:0};return;}
  if(cameraSending||!connected||busy||!Object.values(cameraPending).some(Boolean))return;
  cameraSending=true;const payload=cameraPending;cameraPending={dx:0,dy:0,zoom:0,pan_dx:0,pan_dy:0};
  try{await api({action:'camera',dx:Math.max(-180,Math.min(180,payload.dx)),dy:Math.max(-180,Math.min(180,payload.dy)),zoom:Math.max(-1,Math.min(1,payload.zoom)),pan_dx:Math.max(-2,Math.min(2,payload.pan_dx)),pan_dy:Math.max(-2,Math.min(2,payload.pan_dy))});}
  catch(error){toast(error.message);}
  finally{cameraSending=false;if(Object.values(cameraPending).some(Boolean))flushCamera();}
}
initCameraGestures({frame,toolbar:$('.viewport-top'),
  enabled:()=>connected&&!busy&&(!state?.backend?.capabilities||state.backend.capabilities.includes('camera')),
  onMove:delta=>{for(const [key,value]of Object.entries(delta))cameraPending[key]+=value;flushCamera();}});
initLoadingProgress({request:simulationRequest,getState:()=>state,cancelWait:cancelSimulationWait});
statePoller.start();
window.addEventListener('pagehide',()=>statePoller.stop());
window.addEventListener('pageshow',()=>statePoller.start());
window.dispatchEvent(new Event('studio:initialized'));
