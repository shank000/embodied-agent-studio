import './evaluation_results.css';
import {workspaceFetch} from './connection_state.js';
import {createJobFavorites} from './lab_record_organizer.js';
import {engineLabel} from './engine_label.js';
import {labJobName} from './job_card.js';
import {fetchRunRobotics} from './robotics_charts.js';

const PAGE_SIZE=10;
const active=new Set(['running','queued','starting','submitting','loading','waiting_resource','cancelling']);
const groups=[
  ['all','全部状态'],['running','运行中'],['queued','排队中'],['completed','已结束'],
  ['stopped','已停止 / 中断'],['failed','异常 / 受阻'],
];
const groupByStatus={
  running:'running',starting:'running',loading:'running',waiting_resource:'running',cancelling:'running',
  queued:'queued',submitting:'queued',completed:'completed',succeeded:'completed',
  cancelled:'stopped',canceled:'stopped',stopped:'stopped',interrupted:'stopped',paused:'stopped',
  failed:'failed',error:'failed',blocked:'failed',timed_out:'failed',invalid:'failed',
};
const labels={...Object.fromEntries(groups),cancelled:'已取消',canceled:'已取消',interrupted:'运行中断',
  paused:'已暂停',blocked:'条件不足',waiting_resource:'等待资源',loading:'加载中',starting:'启动中',cancelling:'正在停止'};
const suiteLabels={libero_10:'LIBERO-Long',libero_90:'LIBERO-90',libero_pro:'LIBERO-Pro'};

const normalize=value=>String(value??'').normalize('NFKC').trim().toLowerCase();
const jobEngine=job=>job.spec?.backend||job.frozen_plan?.spec?.backend||'';
const benchmarkName=id=>engineLabel(id,({libero:'LIBERO',mujoco:'MuJoCo',robodojo:'RoboDojo',behavior:'BEHAVIOR',omnigibson:'OmniGibson'})[id]||id||'未记录');
const methods=job=>[...new Set(Object.values(job.frozen_plan?.methods||job.methods||{})
  .map(method=>method?.recipe?.name||method?.name).filter(Boolean))];
const matches=(haystack,query)=>query.every(word=>haystack.includes(word));
const time=new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const runIdPattern=/^[\w.-]{1,140}$/;
const nonterminal=new Set([...active,'not_run','pending']);

export function searchEvaluationBatches(jobs,{query='',engine='',status='all',onlyFavorites=false}={},favorites,taskIndex=new Map()){
  const words=normalize(query).split(/\s+/u).filter(Boolean);
  return jobs.filter(job=>{
    const backend=jobEngine(job);
    if(engine&&backend!==engine||status!=='all'&&groupByStatus[job.status]!==status||onlyFavorites&&!favorites.has(job.id))return false;
    return matches(normalize([labJobName(job),job.id,backend,benchmarkName(backend),...methods(job),taskIndex.get(job.id)].join(' ')),words);
  });
}
function taskKeywords(job){
  const plan=job.frozen_plan||{};
  const candidates=plan.attempts||job.attempts||[];
  const spec=job.spec||plan.spec||{};
  return [...new Set([job.suite,...(spec.seeds||[]).map(seed=>'seed '+seed+' 种子 '+seed),
    ...candidates.flatMap(a=>[a.task_id,a.name,a.instruction,a.suite,suiteLabels[a.suite]])].filter(Boolean))].join(' ');
}
function date(value){
  if(!value)return '时间未记录';
  const stamp=new Date(value);
  return Number.isFinite(stamp.getTime())?time.format(stamp):'时间未记录';
}
function progress(job){
  const aggregate=job.aggregate||{};
  const counts=aggregate.statuses||{};
  const resolved=Object.entries(counts).reduce((sum,[status,n])=>sum+(nonterminal.has(status)?0:n),0);
  const planned=aggregate.planned;
  return Number.isInteger(planned)?resolved+' / '+planned:'—';
}
function batchSuccessRate(job){
  const a=job.aggregate||{};
  const rate=typeof a.final_success_rate==='number'&&Number.isFinite(a.final_success_rate)?a.final_success_rate
    :typeof a.completed_success_rate==='number'&&Number.isFinite(a.completed_success_rate)?a.completed_success_rate
    :typeof a.success_rate==='number'&&Number.isFinite(a.success_rate)?a.success_rate:null;
  return rate;
}
function batchMeanScore(job){
  const a=job.aggregate||{};
  const groups=Array.isArray(a.official_episode_groups)?a.official_episode_groups:[];
  for(const g of groups)if(typeof g?.mean_score==='number'&&Number.isFinite(g.mean_score))return g.mean_score;
  const scores=Array.isArray(a.native_scores)?a.native_scores:[];
  for(const s of scores)if(typeof s?.mean==='number'&&Number.isFinite(s.mean))return s.mean;
  return null;
}
function formatDurationShort(sec){
  if(typeof sec!=='number'||!Number.isFinite(sec)||sec<0)return '—';
  if(sec<60)return sec.toFixed(sec>=10?1:2)+'s';
  const m=Math.floor(sec/60),s=Math.round(sec%60);
  if(m<60)return `${m}分${s?s+'秒':''}`;
  const h=Math.floor(m/60),rm=m%60;
  return `${h}时${rm}分`;
}
function formatBatchCost(job){
  const a=job.aggregate||{};
  const usd=typeof a.cost_known_usd==='number'&&Number.isFinite(a.cost_known_usd)?a.cost_known_usd:null;
  if(usd===null)return '费用未记录';
  const suffix=a.cost_unknown_attempts>0?' (部分)':'';
  return '$'+usd.toFixed(usd>=1?2:4)+suffix;
}
function sortEvaluationBatches(list,mode){
  const copy=[...list];
  if(mode==='sr_desc'){
    copy.sort((a,b)=>(batchSuccessRate(b)??-1)-(batchSuccessRate(a)??-1));
  }else if(mode==='time_asc'){
    copy.sort((a,b)=>(a.aggregate?.elapsed_s??Infinity)-(b.aggregate?.elapsed_s??Infinity));
  }else if(mode==='cost_asc'){
    copy.sort((a,b)=>(a.aggregate?.cost_known_usd??Infinity)-(b.aggregate?.cost_known_usd??Infinity));
  }
  return copy;
}
async function request(path,signal){
  const timeout=AbortSignal.timeout(12000);
  const response=await workspaceFetch(path,{signal:signal?AbortSignal.any([signal,timeout]):timeout});
  if(!response.ok)throw new Error('历史记录读取失败（HTTP '+response.status+'）');
  return response.json();
}
async function readRecords(ids,read,signal){
  const pairs=[];
  let next=0;
  async function worker(){
    while(next<ids.length&&!signal.aborted){
      const id=ids[next++];
      try{pairs.push([id,await read(id)]);}
      catch(error){if(signal.aborted)throw error;}
    }
  }
  await Promise.all(Array.from({length:Math.min(3,ids.length)},worker));
  signal.throwIfAborted();
  return Object.fromEntries(pairs);
}

export function createEvaluationResults({recordsHost,analysisHost,onCompare,onBrowse,onOpenRun,onOpenRound}){
  const doc=recordsHost.ownerDocument;
  const view=doc.defaultView;
  const el=(tag,text,cls)=>{
    const node=doc.createElement(tag);
    if(text!=null)node.textContent=text;
    if(cls)node.className=cls;
    return node;
  };
  const button=(text,fn,classes='secondary small')=>{
    const node=el('button',text,classes);
    node.type='button';
    node.addEventListener('click',fn);
    return node;
  };
  const here=selector=>recordsHost.querySelector(selector);
  const favorites=createJobFavorites(()=>view.localStorage);
  const selected=new Map(), taskIndex=new Map();
  let jobs=[], page=0, loaded=false, lastRead=0, catalogPromise, detailsIndexPromise, taskIndexReady=false;
  let analysisRequest=null, planningRead=null, roboticsRead=null;
  recordsHost.innerHTML=`<section class="eval-batches panel" aria-label="测评批次">
    <div class="eval-batches-head"><div><h3>测评批次</h3><p data-batch-count role="status"></p></div></div>
    <div class="eval-batches-filters">
      <label class="eval-batch-search">搜索批次<input type="search" placeholder="批次名、方法名或基准" autocomplete="off" /></label>
      <label>仿真基准<select data-batch-engine><option value="">全部基准</option></select></label>
      <label>测评状态<select data-batch-status></select></label>
      <label>排序方式<select data-batch-sort><option value="recent">开始时间（最新）</option><option value="sr_desc">成功率（高→低）</option><option value="time_asc">累计耗时（短→长）</option><option value="cost_asc">已知费用（低→高）</option></select></label>
      <label class="eval-batch-favorites"><input type="checkbox" data-batch-favorites />仅收藏</label>
    </div>
    <div class="eval-batches-tools"><span data-batch-index-note></span></div>
    <div class="eval-batches-message" role="status" hidden></div>
    <div class="eval-batches-table"><table><thead><tr><th scope="col">批次 / 方法</th><th scope="col">仿真基准</th><th scope="col">状态</th><th scope="col">成功率 / 进度</th><th scope="col">耗时 / 费用</th><th scope="col">开始时间</th><th scope="col">操作</th></tr></thead><tbody></tbody></table></div>
    <div class="eval-batches-paging"></div>
    <div class="eval-batches-selection"></div>
  </section>`;
  analysisHost.innerHTML=`<section class="eval-compare-picks panel" aria-label="待对比批次"><div class="eval-compare-pick-head"><div><h3>待对比批次</h3><p data-compare-selection></p></div><div class="eval-compare-pick-actions"></div></div><ul></ul></section><div data-compare-output></div>`;
  const query=here('input[type=search]'),engine=here('[data-batch-engine]'),status=here('[data-batch-status]'),sortSelect=here('[data-batch-sort]');
  const messages=here('.eval-batches-message'),rows=here('tbody');
  const favoriteFilter=here('[data-batch-favorites]');
  for(const [key,caption] of groups){
    const option=el('option',caption);
    option.value=key;
    status.append(option);
  }
  const previous=button('上一页',()=>{page--;draw();});
  const next=button('下一页',()=>{page++;draw();});
  const pageLabel=el('span');
  here('.eval-batches-paging').append(previous,pageLabel,next);
  const tools=here('.eval-batches-tools');
  const searchTasks=button('加载任务与种子',loadTaskIndex,'secondary small');
  tools.prepend(searchTasks);
  const selectionBar=here('.eval-batches-selection');
  const selectionCount=el('span');
  const compareButton=button('打开批次对比',()=>onCompare(),'primary-button small');
  selectionBar.append(selectionCount,compareButton);
  const comparePicks=analysisHost.querySelector('ul');
  const runButton=button('校验并对比',()=>run('full'),'primary-button small');
  let observationIndexes={},compareSummaries={},compareMod=null,comparePromise=null,comparison=null;
  const compareOutput=analysisHost.querySelector('[data-compare-output]');
  async function ensureComparison(){
    if(compareMod&&comparison)return {mod:compareMod,ui:comparison};
    if(!comparePromise){
      comparePromise=import('./evaluation_compare_bundle.js').then(mod=>{
        compareMod=mod;
        comparison=mod.createEvaluationComparison(compareOutput,
          {onOpenRun,onOpenRound,onCompareMatched:()=>run('matched'),onCompareObservation:()=>run('observational'),
            onCompareStrict:()=>run('full'),onPlanning:loadPlanning,onRobotics:loadRobotics});
        return {mod,ui:comparison};
      }).catch(error=>{comparePromise=null;throw error;});
    }
    return comparePromise;
  }
  function cancelPlanning(){
    planningRead?.controller.abort();
    planningRead=null;
  }
  function cancelRobotics(){
    roboticsRead?.controller.abort();
    roboticsRead=null;
  }
  async function loadRobotics(report){
    if(!['aligned','observational'].includes(report?.status)||roboticsRead?.report===report)return;
    cancelRobotics();
    const controller=new AbortController(),{signal}=controller;
    roboticsRead={report,controller};
    const {ui}=await ensureComparison();
    ui.updateRobotics?.({loading:true},report);
    try{
      const ids=[...new Set(report.tasks.flatMap(task=>task.cells.flatMap(cell=>cell.runs))
        .map(run=>run.runId).filter(id=>runIdPattern.test(id)))];
      const records=await readRecords(ids,id=>fetchRunRobotics(id,workspaceFetch,signal,compareSummaries[id]||null),signal);
      ui.updateRobotics?.({data:records},report);
    }catch(error){
      if(!signal.aborted)ui.updateRobotics?.({error:error.message},report);
    }
  }
  async function loadPlanning(report){
    if(!['aligned','observational'].includes(report?.status)||planningRead?.report===report)return;
    cancelPlanning();
    const controller=new AbortController(),{signal}=controller;
    planningRead={report,controller};
    const {mod,ui}=await ensureComparison();
    ui.updatePlanning({loading:true},report);
    try{
      const ids=[...new Set(report.tasks.flatMap(task=>task.cells.flatMap(cell=>cell.runs))
        .map(run=>run.runId).filter(id=>runIdPattern.test(id)))];
      const evidence=await readRecords(ids,id=>mod.readEffectivePlan(id,request,signal,observationIndexes[id]),signal);
      ui.updatePlanning({data:mod.summarizePlanningFeatures(report,evidence)},report);
    }catch(error){
      if(!signal.aborted)ui.updatePlanning({error:error.message},report);
    }
  }
  analysisHost.querySelector('.eval-compare-pick-actions').append(button('返回选择批次',()=>onBrowse()),runButton);
  function setMessage(text=''){
    messages.hidden=!text;
    messages.textContent=text;
  }
  function updateSelection(){
    const count=selected.size;
    selectionCount.textContent=count?'已选 '+count+' 个批次':'可勾选批次进行对比';
    compareButton.disabled=count===0;
    runButton.disabled=count===0;
    analysisHost.querySelector('[data-compare-selection]').textContent=count
      ?'已选 '+count+' 个批次。多方法批次会按实际方法分别比较。'
      :'从测评批次列表选择记录。';
    comparePicks.replaceChildren(...[...selected].map(([id,job])=>{
      const row=el('li');
      const remove=button('移除',()=>{
        changeSelection(job,false);
        draw();
      });
      remove.setAttribute('aria-label','移除 '+labJobName(job));
      row.append(el('span',labJobName(job)+' · '+date(job.created_at)),remove);
      return row;
    }));
  }
  function changeSelection(job,checked){
    if(checked)selected.set(job.id,job);else selected.delete(job.id);
    analysisRequest?.abort();
    cancelPlanning();
    cancelRobotics();
    comparison?.update({report:null});
    updateSelection();
  }
  function draw(){
    const filtered=searchEvaluationBatches(jobs,{query:query.value,engine:engine.value,status:status.value,
      onlyFavorites:favoriteFilter.checked},favorites,taskIndex);
    const visible=sortEvaluationBatches(filtered,sortSelect?.value||'recent');
    const pages=Math.max(1,Math.ceil(visible.length/PAGE_SIZE));
    page=Math.max(0,Math.min(page,pages-1));
    here('[data-batch-count]').textContent=loaded?'符合筛选 '+visible.length+' / '+jobs.length+' 批测评':'';
    rows.replaceChildren();
    for(const job of visible.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE)){
      const tr=el('tr');
      const identity=el('td',null,'eval-batch-identity');
      const name=labJobName(job);
      const title=el('a',name);
      title.href='#/lab/job/'+encodeURIComponent(job.id)+'/progress';
      identity.append(title);
      const methodNames=methods(job);
      if(methodNames.length)identity.append(el('small',methodNames.join(' · ')));
      const backend=jobEngine(job);
      const state=el('td');
      const badge=el('span',labels[job.status]||labels[groupByStatus[job.status]]||'状态待核对','eval-batch-state');
      badge.dataset.state=groupByStatus[job.status]||'unknown';
      state.append(badge);

      const srCell=el('td');
      const srWrap=el('div',null,'eval-batch-sr-cell');
      const sr=batchSuccessRate(job), score=batchMeanScore(job);
      const srTop=el('div',null,'eval-batch-sr-top');
      srTop.append(el('strong',sr===null?'—':(sr*100).toFixed(1)+'%'),el('small',progress(job)));
      srWrap.append(srTop);
      if(sr!==null){
        const track=el('div',null,'eval-batch-sr-bar');
        const fill=el('span');
        fill.style.width=Math.max(0,Math.min(100,sr*100)).toFixed(1)+'%';
        track.append(fill);
        srWrap.append(track);
      }
      if(score!==null)srWrap.append(el('small','得分 '+score.toFixed(score>1?1:3),'eval-batch-meta-sub'));
      srCell.append(srWrap);

      const metricCell=el('td');
      const elapsedVal=job.aggregate?.elapsed_s;
      metricCell.append(el('div',formatDurationShort(elapsedVal)),el('small',formatBatchCost(job),'eval-batch-meta-sub'));

      const actions=el('td');
      const toolbar=el('div',null,'eval-batch-actions');
      const favorite=button(favorites.has(job.id)?'★':'☆',()=>{
        const value=!favorites.has(job.id);
        favorites.set(job.id,value);
        if(favoriteFilter.checked&&!value){draw();favoriteFilter.focus();}
        else{
          favorite.textContent=value?'★':'☆';
          favorite.setAttribute('aria-pressed',String(value));
        }
      },'eval-batch-star');
      favorite.setAttribute('aria-label','收藏 '+name);
      favorite.setAttribute('aria-pressed',String(favorites.has(job.id)));
      const check=el('input');
      check.type='checkbox';
      check.setAttribute('aria-label','对比 '+name);
      check.checked=selected.has(job.id);
      check.disabled=active.has(job.status);
      check.addEventListener('change',()=>changeSelection(job,check.checked));
      const compare=el('label',null,'eval-batch-check');
      compare.append(check,el('span','对比'));
      toolbar.append(favorite,compare);
      actions.append(toolbar);
      tr.append(identity,el('td',benchmarkName(backend)),state,srCell,metricCell,el('td',date(job.created_at)),actions);
      [...tr.children].forEach((cell,index)=>{cell.dataset.column=['','仿真基准','状态','成功率 / 进度','耗时 / 费用','开始时间','操作'][index];});
      rows.append(tr);
    }
    here('.eval-batches-table').hidden=!visible.length;
    previous.disabled=page===0;
    next.disabled=page+1>=pages;
    pageLabel.textContent=(page+1)+' / '+pages+' 页';
    here('.eval-batches-paging').hidden=visible.length<=PAGE_SIZE;
    if(loaded)setMessage(visible.length?'':jobs.length?'没有符合筛选条件的测评。':'暂无测评批次。');
    updateSelection();
  }
  async function load(force=false){
    if(catalogPromise)return catalogPromise;
    if(loaded&&!force&&Date.now()-lastRead<20000)return;
    if(!loaded)setMessage('正在读取测评批次…');
    catalogPromise=(async()=>{
      try{
        const result=await request('/api/lab/records/jobs?view=summary');
        if(!Array.isArray(result))throw new Error('测评列表格式异常。');
        jobs=result.filter(job=>['evaluation','benchmark'].includes(job.kind)&&typeof job.id==='string');
        const currentJobs=new Map(jobs.map(job=>[job.id,job]));
        for(const id of selected.keys()){
          const job=currentJobs.get(id);
          if(!job||active.has(job.status))changeSelection(selected.get(id),false);
          else selected.set(id,job);
        }
        const existing=engine.value;
        const values=['',...[...new Set(jobs.map(jobEngine).filter(Boolean))].sort()];
        engine.replaceChildren(...values.map(key=>{
          const option=el('option',key?benchmarkName(key):'全部基准');
          option.value=key;
          return option;
        }));
        engine.value=values.includes(existing)?existing:'';
        if(force&&taskIndexReady){taskIndexReady=false;taskIndex.clear();searchTasks.hidden=false;here('[data-batch-index-note]').textContent='';query.placeholder='批次名、方法名或基准';}
        loaded=true;
        lastRead=Date.now();
        draw();
      }catch(error){setMessage(loaded?'刷新失败，当前显示上一次读取的批次。':error.message+'。可刷新重试。');}
      finally{catalogPromise=null;}
    })();
    return catalogPromise;
  }
  async function loadTaskIndex(){
    if(detailsIndexPromise)return detailsIndexPromise;
    searchTasks.disabled=true;
    const note=here('[data-batch-index-note]');
    note.textContent='正在读取任务与种子索引…';
    detailsIndexPromise=(async()=>{
      try{
        const entries=await request('/api/lab/records/jobs');
        if(!Array.isArray(entries))throw new Error('任务索引格式异常。');
        taskIndex.clear();
        for(const entry of entries)if(entry.id)taskIndex.set(entry.id,taskKeywords(entry));
        taskIndexReady=true;
        query.placeholder='批次、方法、任务、种子或基准';
        searchTasks.hidden=true;
        note.textContent='已启用任务和种子搜索';
        page=0;
        draw();
      }catch(error){note.textContent='任务索引读取失败，可重试。';}
      finally{searchTasks.disabled=false;detailsIndexPromise=null;}
    })();
    return detailsIndexPromise;
  }
  const readJob=(id,signal)=>request('/api/lab/records/jobs/'+encodeURIComponent(id),signal);
  async function run(scope){
    if(!selected.size)return;
    analysisRequest?.abort();
    cancelPlanning();
    cancelRobotics();
    const controller=new AbortController();
    analysisRequest=controller;
    const {signal}=controller;
    runButton.disabled=true;
    let ui=comparison;
    try{
      const bundle=await ensureComparison();
      signal.throwIfAborted();
      const {mod}=bundle;ui=bundle.ui;
      ui.update({loading:true});
      const selection=[...selected.keys()];
      const detail=await readRecords(selection,id=>readJob(id,signal),signal);
      if(selection.some(id=>!Object.hasOwn(detail,id)))throw new Error('有已选批次暂时无法读取，请重新校验。');
      const series=selection.flatMap(id=>mod.evaluationSeries(detail[id]));
      const options={scope,sourceJobs:{...detail}};
      let report=mod.compareEvaluations(series,options);
      const checkedSources=new Set(selection);
      // A merged rerun may originate from a second merged rerun.
      for(let depth=0;depth<12;depth++){
        const pending=report.sourceJobIds.filter(id=>!checkedSources.has(id)&&runIdPattern.test(id));
        if(!pending.length)break;
        pending.forEach(id=>checkedSources.add(id));
        Object.assign(options.sourceJobs,await readRecords(pending,id=>readJob(id,signal),signal));
        report=mod.compareEvaluations(series,options);
      }
      const ids=(report.evidenceRunIds||[]).filter(id=>runIdPattern.test(id));
      if(ids.length){
        options.summaries=await readRecords(ids,id=>request('/api/runs/'+encodeURIComponent(id)+'/artifact/summary.json',signal),signal);
        report=mod.compareEvaluations(series,options);
      }
      if(scope==='observational'&&report.observationRunIds.length){
        options.roundsByRun=await readRecords(report.observationRunIds,id=>mod.readInteractionIndex(id,request,signal),signal);
        report=mod.compareEvaluations(series,options);
      }
      if(['aligned','observational'].includes(report.status)){
        const incomplete=[...new Set(report.tasks.flatMap(task=>task.cells.flatMap(cell=>cell.runs))
          .filter(run=>run.tokens===null||run.partialTokens).map(run=>run.runId).filter(id=>runIdPattern.test(id)))];
        if(incomplete.length){
          options.usage=await readRecords(incomplete,id=>request('/api/lab/runs/'+encodeURIComponent(id)+'/usage',signal),signal);
          report=mod.compareEvaluations(series,options);
        }
      }
      signal.throwIfAborted();
      observationIndexes=options.roundsByRun||{};
      compareSummaries=options.summaries||{};
      ui.update({report});
    }catch(error){
      if(!signal.aborted){
        if(ui)ui.update({error:error.name==='TimeoutError'?'读取归档超时，可重新校验。':error.message});
        else setMessage(error.message||'对比模块加载失败，请重试。');
      }
    }finally{
      if(analysisRequest===controller)runButton.disabled=selected.size===0;
    }
  }
  for(const input of [query,engine,status,sortSelect,favoriteFilter])if(input)input.addEventListener(input===query?'input':'change',()=>{page=0;draw();});
  view.addEventListener('storage',event=>{if(favorites.matchesStorageEvent(event)&&loaded)draw();});
  draw();
  return {load};
}
