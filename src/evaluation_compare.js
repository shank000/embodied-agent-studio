import {summarizeTaskTokens,taskTokens} from './lab_task_tokens.js';

const list=value=>Array.isArray(value)?value:[];
const record=value=>value&&typeof value==='object'&&!Array.isArray(value)?value:null;
const text=value=>typeof value==='string'&&value.trim()?value.trim():null;
const present=value=>value!==null&&value!==undefined;
const count=value=>Number.isSafeInteger(value)&&value>=0?value:null;
const positive=value=>typeof value==='number'&&Number.isFinite(value)&&value>0?value:null;
const seconds=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0?value:null;
const flag=value=>typeof value==='boolean'?value:null;
const sha256=value=>typeof value==='string'&&/^[a-f0-9]{64}$/i.test(value)?value.toLowerCase():null;
const runId=value=>typeof value==='string'&&/^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$/.test(value)?value:null;
const terminal=new Set(['completed','failed','timed_out','cancelled','interrupted','blocked']);
const collator=new Intl.Collator('zh-CN',{numeric:true});
const evidence=(obj,id)=>Object.hasOwn(obj||{},id)?obj[id]:null;
const planOf=job=>record(job?.frozen_plan)||{};
const specOf=job=>record(planOf(job).spec)||record(job?.spec)||{};

const harnessNames={qwen_code:'Qwen Code',workbench:'工作台视觉闭环',uni_robot_agent:'uni-robot-agent',
  codex_cli:'Codex CLI',claude_code:'Claude Code',kimi_code:'Kimi Code',dsh:'DeepSeek Harness'};

function reportSeries(series,verified,summaries) {
  const rows=series.map(({id,label,jobId,methodId,batchLabel},index)=>{
    const harnesses=[...new Set(verified.map(trials=>{
      const summary=evidence(summaries,trials[index].runId);
      return text(summary?.harness)||text(summary?.settings?.harness);
    }).filter(Boolean))];
    const name=harnesses.length===1?(harnessNames[harnesses[0]]||harnesses[0]):null;
    const display=name&&!label.toLowerCase().includes(name.toLowerCase())?label+' · '+name:label;
    return {id,label:display,jobId,methodId,batchLabel};
  });
  const frequencies=new Map();
  for(const row of rows)frequencies.set(row.label,(frequencies.get(row.label)||0)+1);
  return rows.map(row=>frequencies.get(row.label)>1
    ?{...row,label:row.label+' · '+row.jobId.slice(-6)+'/'+row.methodId.slice(-4)}:row);
}

export function evaluationSeries(job) {
  if(job?.kind!=='evaluation'||!text(job.id))return [];
  const spec=specOf(job), frozen=planOf(job);
  const attempts=list(job.attempts).filter(record);
  const methods=record(frozen.methods)||record(job.methods)||{};
  const ids=[...new Set([
    ...list(spec.method_ids),spec.method_id,...Object.keys(methods),...attempts.map(row=>row.method_id),
  ].map(text).filter(Boolean))];
  if(!ids.length)ids.push('legacy');
  const batchLabel=text(job.display_name)||text(job.name)||job.id;
  return ids.map(methodId=>{
    const method=evidence(methods,methodId)||(ids.length===1?frozen.method:null);
    const label=text(method?.recipe?.name)||text(method?.name)||batchLabel;
    const rows=attempts.filter(row=>row.method_id===methodId||(ids.length===1&&!text(row.method_id)));
    return {id:`${job.id}:${methodId}`,label,jobId:job.id,methodId,batchLabel,job,attempts:rows,
      unassigned:ids.length>1&&attempts.some(row=>!text(row.method_id))};
  });
}

function normalizedRepeat(row,job) {
  const repeat=count(row.repeat_index);
  if(repeat>0)return repeat;
  if(present(row.repeat_index))return null;
  const spec=specOf(job);
  const planned=[spec.repeats,spec.task_repeats?.[row.key],row.repeat_count];
  // v2 archives predate explicit repeat_index and represent one attempt per seed.
  return planned.some(value=>present(value)&&value!==1)?null:1;
}

function trialIdentity(row,job) {
  const scene=text(row.scene_id), task=text(row.task_id), seed=count(row.seed), repeat=normalizedRepeat(row,job);
  if(!scene||!task||seed===null||repeat===null)return null;
  return {key:JSON.stringify([scene,task,seed,repeat]), taskKey:JSON.stringify([scene,task]), scene,task,seed,repeat};
}

function trialIndex(series,issue) {
  const trials=new Map(), duplicates=new Set(), seenRunIds=new Set();
  if(series.unassigned)issue('unassigned_method','部分子任务没有可核验的方法归属。');
  for(const row of series.attempts){
    const id=trialIdentity(row,series.job);
    if(!id){issue('sample_identity','部分子任务缺少任务、场景、种子或重复次数证据。');continue;}
    if(trials.has(id.key)){
      duplicates.add(id.key);
      issue('duplicate_sample','批次含重复的任务、种子和重复序号，需核对试验归属。');
    }
    const archivedId=runId(row.run_id);
    if(archivedId){
      if(seenRunIds.has(archivedId))issue('duplicate_run','同一运行归档关联至多个试验样本。');
      seenRunIds.add(archivedId);
    }
    trials.set(id.key,{...id,row,series,runId:archivedId});
  }
  return {trials,duplicates};
}

function executionSource(trial,sourceJobs,sourceJobIds,missing) {
  let job=trial.series.job, row=trial.row;
  const visited=new Set([job.id]);
  const reject=()=>{
    missing('retest_source','部分重测结果缺少可核验的来源计划。');
    return null;
  };
  while(present(row.retest_result)){
    const retest=record(row.retest_result), sourceId=text(retest?.job_id);
    if(!sourceId||visited.has(sourceId))return reject();
    visited.add(sourceId);
    sourceJobIds.add(sourceId);
    const sourceJob=evidence(sourceJobs,sourceId), index=count(retest.attempt_index);
    const sourceRow=index===null?null:sourceJob?.attempts?.[index];
    if(sourceJob?.id!==sourceId||!trial.runId||sourceRow?.run_id!==trial.runId||
       trialIdentity(sourceRow,sourceJob)?.key!==trial.key)return reject();
    job=sourceJob;
    row=sourceRow;
  }
  // Legacy replaced or resumed rows may omit the originating execution plan.
  if(list(row.previous_attempts).length)return reject();
  return {job,row};
}

function comparableValue(sources,read,code,label,different,missing,format=String) {
  const values=sources.filter(Boolean).map(read);
  const unique=[...new Set(values.filter(present))];
  if(unique.length>1){
    const suffix=format?`（${unique.sort(collator.compare).map(format).join(' / ')}）`:'';
    different(code,`${label}不同${suffix}。`);
  }
  if(values.some(value=>!present(value)))missing(code,`部分试验缺少${label}证据。`);
}

const formatSteps=value=>value>=10000&&value%10000===0?`${value/10000} 万步`:`${value.toLocaleString('zh-CN')} 步`;
const formatSeconds=value=>`${value} 秒`;
const stableRecord=value=>{
  const obj=record(value);
  return obj&&Object.keys(obj).length?JSON.stringify(Object.keys(obj).sort().map(key=>[key,obj[key]])):null;
};

const initialDigest=summary=>summary?.artifacts?.checkpoints?.initial?.path==='checkpoints/initial.json'
  ?sha256(summary.artifacts.checkpoints.initial.sha256):null;
const environmentFields=['engine_id','engine_version','source_revision','control_frame','state_schema',
  'action_mode','evaluator_source','evaluator_version'];
function equalArchived(values){
  return values.length>1&&values[0]!=null&&values.every(value=>value===values[0]);
}
function physicalAgreement(summaries){
  return environmentFields.every(key=>equalArchived(summaries.map(s=>text(s?.backend?.[key]))))
    &&equalArchived(summaries.map(s=>stableRecord(s?.backend?.runtime_packages)));
}

const observationBudgetCodes=new Set(['steps','archive_steps','archive_rounds']);
const observationRegistrationCodes=new Set(['catalog','runtime']);

function observationBudget(trials,sources,saved,issues,archives) {
  if(!archives.paired||!archives.initial||!archives.environment||!sources.every(Boolean)||
     !equalArchived([...saved.map(summary=>text(summary.task)),...sources.map(({row})=>text(row.instruction))])||
     [...issues.values()].some(({kind,code})=>kind!=='different'||
       !observationBudgetCodes.has(code)&&!observationRegistrationCodes.has(code)))return null;
  const rounds=saved.map(summary=>count(summary.settings?.max_rounds));
  const steps=saved.map(summary=>count(summary.settings?.max_environment_steps));
  if(rounds.some(value=>!value)||steps.some(value=>!value))return null;
  const lowestRoundCap=Math.min(...rounds), lowestStepCap=Math.min(...steps);
  let simTimeControlled=false;
  let hasRunError=false;
  for(const [index,{job,row}] of sources.entries()){
    const summary=saved[index], mode=summary.backend?.action_mode;
    if(summary.kind!=='agent'||summary.harness_mode!=='autonomous'||
       specOf(job).max_steps!==steps[index]||
       count(row.round)===null||row.round>=lowestRoundCap) return null;
    const completed=row.status==='completed'&&row.evaluation_valid===true&&typeof row.success==='boolean'&&
      !present(row.limit_reached)&&summary.metrics?.evaluation?.success===row.success&&
      (row.success?summary.status==='verified':summary.status==='unverified');
    const timedOut=row.status==='timed_out'&&row.limit_reached==='max_wall_time'&&summary.status==='stopped';
    // An archived execution error is an observed outcome. Its budget still needs the
    // same control evidence and round-index check as every other run in the group.
    const failure=text(row.error);
    const archivedError=row.status==='failed'&&summary.status==='error'&&row.success!==true&&
      !present(row.limit_reached)&&failure!==null&&failure===text(summary.message);
    if(!completed&&!timedOut&&!archivedError)return null;
    if(archivedError)hasRunError=true;
    if(mode==='text'||mode==='discrete'){
      const used=count(summary.metrics?.environment_steps);
      if(used===null||used>=lowestStepCap)return null;
    }else{
      // LIBERO autonomous TCP control limits simulated seconds, even when a step cap is configured.
      if(summary.backend?.engine_id!=='libero'||mode!=='tcp_pose'||
         seconds(summary.metrics?.sim_time_s)===null||present(summary.metrics?.environment_steps))return null;
      simTimeControlled=true;
    }
  }
  return {trials,lowestRoundCap,simTimeControlled,hasRunError};
}

function lastArchivedRound(run,roundsByRun){
  const index=evidence(roundsByRun,run.runId);
  if(index?.run_id!==run.runId||index.active!==false||!Array.isArray(index.issues)||index.issues.length||
     !Array.isArray(index.index)||!index.index.length)return null;
  const numbers=new Set(index.index.map(row=>count(row?.round)));
  if(numbers.has(null)||numbers.has(0)||numbers.size!==index.index.length)return null;
  let last=0;
  for(const number of numbers)last=Math.max(last,number);
  return last===numbers.size&&last>=run.row.round?last:null;
}

function verifyTrial(trials,{summaries,sourceJobs},sourceJobIds) {
  const issues=new Map();
  const different=(code,message)=>issues.set(`different:${code}`,{kind:'different',code,message});
  const missing=(code,message)=>issues.set(`missing:${code}`,{kind:'missing',code,message});
  if(trials.some(trial=>!trial)){
    different('sample_set','所选方法的任务、种子或重复样本集合不同。');
    return {issues,eligible:false};
  }
  const sources=trials.map(trial=>executionSource(trial,sourceJobs,sourceJobIds,missing));
  const compare=(read,code,label,format)=>comparableValue(sources,read,code,label,different,missing,format);
  compare(({job})=>text(specOf(job).backend),'backend','仿真后端');
  compare(({job})=>text(specOf(job).robot),'robot','机器人');
  compare(({job})=>text(specOf(job).protocol),'protocol','测评协议');
  compare(({job})=>sha256(planOf(job).catalog_hash),'catalog','任务目录快照指纹（含运行时登记）',null);
  comparableValue(sources.filter(source=>source?.row.run_id),({row})=>sha256(row.execution_runtime?.fingerprint),
    'runtime','运行时登记指纹',different,missing,null);
  compare(({job})=>positive(specOf(job).max_steps),'steps','控制步预算',formatSteps);
  compare(({job})=>positive(specOf(job).max_sim_time_s),'sim_budget','仿真时长预算',formatSeconds);
  compare(({job})=>positive(specOf(job).max_wall_time_s),'wall_budget','墙钟预算',formatSeconds);
  compare(({job})=>flag(specOf(job).record_video),'record_video','录像设置',value=>value?'开启':'关闭');
  const validRuns=trials.every(({row,runId})=>terminal.has(row.status)&&runId);
  if(!validRuns)missing('execution_archive','部分子任务未执行完或缺少已保存的运行归档。');
  const distinctRuns=new Set(trials.map(trial=>trial.runId).filter(Boolean)).size===trials.length;
  if(validRuns&&!distinctRuns)missing('shared_run','部分方法引用了同一运行归档，需独立试验证据。');
  const saved=trials.map((trial,index)=>{
    if(!trial.runId)return null;
    const summary=evidence(summaries,trial.runId);
    if(summary?.run_id!==trial.runId||!text(summary.ended_at))return null;
    if(summary.scene_id!==trial.scene||summary.seed!==trial.seed){
      missing('archive_identity','部分归档的场景或种子与该试验不一致。');
      return null;
    }
    const source=sources[index];
    const archivedTask=text(summary.task_id)||text(summary.metrics?.evaluation?.task_id);
    const plannedText=text(trial.row.instruction)||text(trial.row.name);
    if(archivedTask?archivedTask!==trial.task:!plannedText||text(summary.task)!==plannedText){
      missing('archive_identity','部分归档的任务与该试验不一致或缺少任务证据。');
      return null;
    }
    const spec=specOf(source?.job);
    if(spec.robot&&summary.robot!==spec.robot||spec.backend&&summary.backend?.engine_id!==spec.backend){
      missing('archive_identity','部分归档的机器人或仿真后端与执行计划不一致。');
      return null;
    }
    return summary;
  });
  const conditionsDiffer=[...issues.values()].some(issue=>issue.kind==='different');
  if(validRuns&&distinctRuns&&!conditionsDiffer&&saved.some(summary=>!summary))
    missing('summary','部分子任务的运行摘要尚未核验。');
  if(saved.some(Boolean)){
    const archived=(read,code,label,format)=>comparableValue(saved,read,code,label,different,missing,format);
    archived(initialDigest,'initial','初始检查点指纹',null);
    archived(summary=>text(summary.backend?.engine_version),'engine_version','实际仿真版本');
    archived(summary=>text(summary.backend?.source_revision),'source_revision','仿真代码版本',null);
    archived(summary=>text(summary.backend?.control_frame),'control_frame','控制坐标系');
    archived(summary=>text(summary.backend?.state_schema),'state_schema','仿真状态结构');
    archived(summary=>text(summary.backend?.action_mode),'action_mode','仿真动作模式');
    archived(summary=>stableRecord(summary.backend?.runtime_packages),'runtime_packages','仿真依赖版本',null);
    archived(summary=>text(summary.backend?.evaluator_source),'evaluator_source','环境验收方式');
    archived(summary=>text(summary.backend?.evaluator_version),'evaluator_version','环境验收版本');
    archived(summary=>positive(summary.settings?.max_sim_time_s),'archive_sim_budget','实际运行仿真时限',formatSeconds);
    archived(summary=>positive(summary.settings?.max_environment_steps),'archive_steps','实际运行控制步上限',formatSteps);
    archived(summary=>positive(summary.settings?.max_rounds),'archive_rounds','实际运行轮次上限', value=>formatSteps(value).replace(/步$/u,'轮'));
    archived(summary=>positive(summary.settings?.timeout_s),'request_timeout','单次模型请求时限',formatSeconds);
    archived(summary=>positive(summary.settings?.action_timeout_s),'action_timeout','动作执行时限',formatSeconds);
    archived(summary=>flag(summary.settings?.record_video),'archive_video','实际运行录像设置',value=>value?'开启':'关闭');
    archived(summary=>seconds(summary.settings?.action_stall_timeout_s),'action_stall_timeout','动作停滞时限',formatSeconds);
    archived(summary=>flag(summary.settings?.evaluator_stop),'evaluator_stop','验收通过后的停止策略',value=>value?'立即停止':'继续执行');
    archived(summary=>flag(summary.settings?.one_round),'one_round','单轮运行设置',value=>value?'开启':'关闭');
  }
  const eligible=validRuns&&distinctRuns&&![...issues.values()].some(issue=>issue.kind==='different');
  const diagnostic=validRuns&&distinctRuns&&![...issues.values()].some(issue=>
    issue.kind==='different'&&['backend','robot','protocol'].includes(issue.code));
  const archives={
    paired:saved.every(Boolean),
    initial:equalArchived(saved.map(initialDigest)),
    environment:physicalAgreement(saved),
  };
  const observation=diagnostic?observationBudget(trials,sources,saved,issues,archives):null;
  return {issues,eligible,diagnostic,archives,observation};
}

function outcome(row) {
  if(row.status==='timed_out')return 'timedOut';
  if(row.status==='failed')return 'errors';
  if(row.status!=='completed')return 'skipped';
  if(row.evaluation_valid!==true||typeof row.success!=='boolean')return 'unverified';
  return row.success?'passed':'notPassed';
}

function recordedCostUsd(cost) {
  if (!cost || typeof cost !== 'object') return null;
  const exact = seconds(cost.amount_usd);
  if (exact !== null) return exact;
  if (cost.known_amount_available === true || cost.status === 'complete') {
    return seconds(cost.known_amount_usd);
  }
  return null;
}

function archivedRun(trial,{summaries,usage}) {
  const {row,runId,seed,repeat}=trial, summary=evidence(summaries,runId);
  const timing=seconds(row.elapsed_s);
  const rawUsage=evidence(usage,runId);
  const usageArchive=rawUsage?.run_id===runId&&rawUsage.active===false?rawUsage:null;
  const usageSummary=summarizeTaskTokens(usageArchive);
  const metric=taskTokens(row,usageSummary);
  const tokenEvidence=usageSummary?.evidence??(metric.value===null
    ?{kind:usageArchive?'no_usage_receipt':'usage_archive_unavailable'}:null);
  const simTimeS=seconds(summary?.metrics?.sim_time_s);
  const costUsd=recordedCostUsd(row.cost)??recordedCostUsd(summary?.cost);
  const ev=summary?.metrics?.evaluation;
  const qScore=seconds(ev?.q_score?.final)??seconds(ev?.q_score)??seconds(ev?.progress)??seconds(row.score);
  return {runId,seed,repeat,outcome:outcome(row),tokens:metric.value,
    partialTokens:metric.partial,tokenEvidence,wallTimeS:timing??seconds(summary?.metrics?.wall_time_s),
    wallBasis:timing!==null?'attempt':'archive',simTimeS,costUsd,qScore,
    status:text(row.status)||text(summary?.status),error:text(row.error)||text(summary?.message),
    limitReached:text(row.limit_reached),everSuccess:ev?.ever_success===true};
}

function median(values) {
  if(!values.length)return null;
  const order=[...values].sort((a,b)=>a-b), mid=Math.floor(order.length/2);
  return order.length%2?order[mid]:(order[mid-1]+order[mid])/2;
}

function summarizeMetric(runs,pairs,key,isPaired) {
  const values=runs.filter((_,index)=>isPaired(pairs[index])).map(run=>run[key]);
  const partial=key==='tokens'?runs.filter(run=>run.tokens!==null&&run.partialTokens).length:0;
  const missing=runs.filter(run=>run[key]===null).length;
  return {median:median(values),values,samples:values.length,missing,partial,
    excluded:runs.length-values.length-missing-partial};
}
const knownOutcome=new Set(['passed','notPassed','timedOut']);
const completeResults=pair=>pair.every(run=>knownOutcome.has(run.outcome));
const completeTokens=pair=>pair.every(run=>run.tokens!==null&&!run.partialTokens);
const completeTime=pair=>pair.every(run=>run.wallTimeS!==null&&run.wallBasis===pair[0].wallBasis);

const formatCount=new Intl.NumberFormat('zh-CN');

function tokenEvidenceNotes(runs){
  const sets=new Map();
  for(const {tokenEvidence} of runs){
    if(!tokenEvidence)continue;
    const {kind}=tokenEvidence;
    if(!sets.has(kind))sets.set(kind,[]);
    sets.get(kind).push(tokenEvidence);
  }
  const notes=[];
  for(const [kind,items] of sets){
    const count=formatCount.format(items.length);
    if(kind==='qwen_requests'){
      const total=field=>formatCount.format(items.reduce((n,row)=>n+(row[field]||0),0));
      notes.push('已归档 Qwen Code 请求有用量回执 '+total('withUsage')+' / '+total('requests')+' 条，会话总量未核验。');
      if(items.some(row=>row.cancelled))notes.push(total('cancelled')+' 条请求在停止前未收到用量回执。');
      if(items.some(row=>row.failed))notes.push(total('failed')+' 条失败请求未收到用量回执。');
      if(items.some(row=>row.otherMissing))notes.push(total('otherMissing')+' 条请求的归档缺少用量字段。');
    }else if(kind==='qwen_session_missing'){
      notes.push(count+' 项使用旧版 Qwen Code，仅归档会话汇总，结束时未收到用量回执。');
    }else if(kind==='no_usage_receipt'){
      notes.push(count+' 项历史调用已读取，归档没有可核验的 Token 用量。');
    }else if(kind==='usage_archive_unavailable'){
      notes.push(count+' 项未能读取到可核验的历史调用用量。');
    }
  }
  return notes;
}

function makeTasks(verification,options,observational) {
  const tasks=new Map();
  for(const trials of verification){
    const first=trials[0];
    if(!tasks.has(first.taskKey)){
      tasks.set(first.taskKey,{id:first.taskKey,label:text(first.row.name)||text(first.row.scene_name)||first.task,pairs:[]});
    }
    tasks.get(first.taskKey).pairs.push(trials.map(trial=>archivedRun(trial,options)));
  }
  return [...tasks.values()].map(({id,label,pairs})=>{
    const pairedResults=pairs.filter(completeResults);
    const cells=pairs[0].map((_,index)=>{
      const runs=pairs.map(pair=>pair[index]);
      const results={passed:0,notPassed:0,timedOut:0,errors:0,unverified:0,skipped:0};
      for(const run of runs)results[run.outcome]++;
      const valid=results.passed+results.notPassed+results.timedOut;
      const pairedPasses=pairedResults.filter(pair=>pair[index].outcome==='passed').length;
      const pairedValid=pairedResults.length;
      const tokens=summarizeMetric(runs,pairs,'tokens',completeTokens);
      if(observational){
        tokens.observedMedian=median(runs.map(run=>run.tokens).filter(value=>value!==null));
        tokens.observedComplete=runs.every(run=>{
          const proof=run.tokenEvidence;
          return run.tokens!==null&&(!run.partialTokens||proof?.kind==='qwen_requests'&&proof.withUsage===proof.requests);
        });
      }
      const notes=tokenEvidenceNotes(runs);
      if(notes.length)tokens.evidenceNotes=notes;
      return {planned:runs.length,...results,valid,pairedPasses,pairedValid,
        successRate:pairedValid?pairedPasses/pairedValid:null,tokens,
        wallTimeS:summarizeMetric(runs,pairs,'wallTimeS',completeTime),runs};
    });
    return {id,label,cells};
  });
}

/**
 * A strict report uses the same trial population for all methods. A separate
 * explicit matched scope discards every sample with unverifiable conditions.
 */
export function compareEvaluations(series,{summaries={},usage={},sourceJobs={},roundsByRun=null,scope='full'}={}) {
  const chosen=list(series).filter(series=>record(series?.job)&&Array.isArray(series.attempts));
  const reasons=new Map();
  let invalidSelection=false;
  function globalIssue(code,message) {
    invalidSelection=true;
    reasons.set(code,{kind:'missing',code,message});
  }
  if(chosen.length<2||new Set(chosen.map(series=>series.id)).size!==chosen.length)
    globalIssue('selection','请选择至少两份不同的方法执行记录。');
  if(chosen.some(series=>['queued','running','paused','cancelling','cancel_requested'].includes(series.job.status)))
    globalIssue('active_job','部分批次仍在进行，请在归档稳定后比较。');
  const indexes=chosen.map(series=>trialIndex(series,globalIssue));
  const keys=new Set(indexes.flatMap(({trials})=>[...trials.keys()]));
  if(!keys.size)globalIssue('empty','所选测评没有可核验的任务样本。');
  const verified=[], observationTrials=[], evidenceRunIds=new Set(), sourceJobIds=new Set();
  let potentialTrials=0;
  const archiveEvidence={paired:0,initial:0,environment:0};
  for(const key of keys){
    if(indexes.some(({duplicates})=>duplicates.has(key)))continue;
    const trials=indexes.map(({trials})=>trials.get(key));
    const {issues,eligible,diagnostic,archives,observation}=verifyTrial(trials,{summaries,sourceJobs},sourceJobIds);
    if(eligible)potentialTrials++;
    if(eligible||diagnostic)for(const trial of trials)evidenceRunIds.add(trial.runId);
    if(archives)for(const key of Object.keys(archiveEvidence))if(archives[key])archiveEvidence[key]++;
    if(!issues.size&&eligible)verified.push(trials);
    if(observation)observationTrials.push(observation);
    for(const [issueKey,issue] of issues){
      const old=reasons.get(issueKey);
      if(old)old.count++;
      else reasons.set(issueKey,{...issue,count:1});
    }
  }
  const scopeMatched=scope==='matched';
  const matchedTrials=invalidSelection?0:verified.length;
  const canChart=!invalidSelection&&matchedTrials>0&&(scopeMatched||matchedTrials===keys.size);
  const diagnostics=[...reasons.values()].sort((a,b)=>Number(a.kind!=='different')-Number(b.kind!=='different'));
  const budgetDifferences=diagnostics.filter(({kind,code})=>kind==='different'&&observationBudgetCodes.has(code));
  const candidate=!invalidSelection&&keys.size>0&&observationTrials.length===keys.size&&budgetDifferences.length>0;
  const readObservation=scope==='observational';
  const observationRunIds=candidate?observationTrials.flatMap(({trials})=>trials.map(trial=>trial.runId)):[];
  const lowestRoundCap=candidate?Math.min(...observationTrials.map(row=>row.lowestRoundCap)):null;
  let checkedTrials=0, maxObservedRound=0;
  if(candidate&&roundsByRun){
    for(const {trials} of observationTrials){
      const rounds=trials.map(trial=>lastArchivedRound(trial,roundsByRun));
      if(rounds.every(round=>round!==null&&round<lowestRoundCap)){
        checkedTrials++;
        maxObservedRound=Math.max(maxObservedRound,...rounds);
      }
    }
  }
  const observational=readObservation&&candidate&&checkedTrials===keys.size;
  const observationBlocked=readObservation&&roundsByRun&&!observational&&!canChart
    ?'无法确认所有配对试验均低于较小的轮次上限。请核对历史执行记录后重试。':null;
  const observation=candidate&&!observationBlocked?{trials:keys.size,checkedTrials,lowestRoundCap,maxObservedRound,
    trialsWithRunErrors:observationTrials.filter(row=>row.hasRunError).length,
    simTimeControlledTrials:observationTrials.filter(row=>row.simTimeControlled).length,
    budgetDifferences:budgetDifferences.filter(row=>row.code!=='steps'),
    registrationDifferences:diagnostics.filter(({kind,code})=>kind==='different'&&observationRegistrationCodes.has(code)),
  }:null;
  const chartTrials=observational?observationTrials.map(row=>row.trials):verified;
  return {
    status:observational?'observational':canChart?'aligned':diagnostics.some(issue=>issue.kind==='different')?'incompatible':'unverified',
    scope:observational?'observational':scopeMatched?'matched':'full',
    series:reportSeries(chosen,chartTrials,summaries),
    observation,observationBlocked,observationRunIds,
    reasons:diagnostics,archiveEvidence,
    plannedTrials:keys.size,
    matchedTrials,excludedTrials:keys.size-matchedTrials,potentialTrials:invalidSelection?0:potentialTrials,
    evidenceRunIds:invalidSelection?[]:[...evidenceRunIds],
    sourceJobIds:invalidSelection?[]:[...sourceJobIds],
    tasks:canChart||observational?makeTasks(chartTrials,{summaries,usage},observational):[],
  };
}
