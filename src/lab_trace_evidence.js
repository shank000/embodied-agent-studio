// Compatibility reader for workspaces still running an executor without the
// compact evidence endpoint. Read only bounded byte ranges of the same run log.
import {publicOutputText,publicSummaryText} from './call_output.js';
const tailSize=256*1024, historyChunk=1024*1024, maxSamples=12000;
const decoder=new TextDecoder();
const recorded=new Set(['start','round_start','round_end','finish']);
const publicEvents=new Set(['model_output','harness_event','inference','plan','tool_call']);
const publicTools=new Map([
  ['execute_action','请求执行机器人动作'],
  ['actor_act','请求策略模型执行动作'],
  ['run_policy','调用策略模型'],
  ['verify_task','请求环境验收'],
  ['finish','请求结束任务'],
]);
const maxPublicUpdates=10, maxPublicText=1000;
export const finiteNumber=value=>typeof value==='number'&&Number.isFinite(value)?value:null;
const seconds=(end,start)=>Number.isFinite(end)&&Number.isFinite(start)&&end>=start?(end-start)/1000:null;
const positive=value=>finiteNumber(value)>0?value:null;
const checkStatus=value=>typeof value==='boolean'?value:null;

function sample(value,round,stamp){
  if(!value||typeof value!=='object')return null;
  const checks=(Array.isArray(value.checks)?value.checks:[]).flatMap(check=>{
    const id=check?.key??check?.id;
    if(typeof id!=='string'||!id)return [];
    const measured=finiteNumber(check.actual??check.value),passed=checkStatus(check.passed);
    if(measured===null&&passed===null)return [];
    const expected=typeof check.expected==='string'?check.expected.trim().match(/^(<=|>=|==|<|>|≤|≥|=)\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)$/i):null;
    return [{id,label:typeof check.label==='string'?check.label:id,passed,value:measured,
      threshold:finiteNumber(check.threshold??check.expected)??(expected?finiteNumber(Number(expected[2])):null),
      operator:typeof check.operator==='string'?check.operator:expected?.[1]??null,
      unit:typeof check.unit==='string'?check.unit:null}];
  });
  const success=checkStatus(value.success);
  if(!checks.length&&success===null)return null;
  return {round:finiteNumber(round),stamp,success,checks,task:value.task_id};
}

function remember(trace,evidence,key){
  if(!evidence)return;
  if(trace.samples.size>=maxSamples&&!trace.samples.has(key)){
    // Allow the newest point through while labeling an incomplete trace.
    trace.samples.delete(trace.samples.keys().next().value);trace.truncated=true;
  }
  trace.samples.set(key,evidence);
}

function publicText(value) {
  if(typeof value!=='string')return '';
  const text=value.trim();
  if(text.startsWith('{')||text.startsWith('[')) {
    // A structured action may contain controls and full tool arguments. Only
    // expose its designated public action explanation, if present.
    try {
      const action=JSON.parse(text);
      return typeof action?.explanation==='string'?boundedText(action.explanation):'';
    }catch{return '';}
  }
  return boundedText(text);
}

function boundedText(value) {
  if(typeof value!=='string')return '';
  const text=value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g,'').trim();
  return text.length>maxPublicText?text.slice(0,maxPublicText-1).trimEnd()+'…':text;
}

function fromOfficialOpenAI(trace) {
  return trace.provider==='openai'&&/^https:\/\/api\.openai\.com(?:\/v1)?\/?$/i.test(trace.settings.base_url??'');
}


function publicUpdates(trace,{event,data}) {
  if(event==='model_output'&&data.provider==='openai'&&trace.harness==='workbench'&&fromOfficialOpenAI(trace)&&Array.isArray(data.reasoning)) {
    const text=data.reasoning.flatMap(item=>Array.isArray(item?.summary)?item.summary:[])
      .filter(part=>part?.type==='summary_text'&&typeof part.text==='string').map(part=>part.text).join('\n');
    return [['summary',boundedText(text)]];
  }
  if(event==='harness_event') {
    if(data.type==='text')return [['message',publicText(publicOutputText(data.text))]];
    const summary=data.public_reasoning_summary;
    if(summary)return [['summary',boundedText(publicSummaryText({...summary,availability:'returned'}))]];
  }
  if(event==='inference'&&data.usage_scope!=='harness_session')return [
    ['message',publicText(publicOutputText(data.public_text))],
    ['summary',boundedText(publicSummaryText(data.reasoning))],
  ];
  if(event==='plan'&&Array.isArray(data.steps)&&Number.isInteger(data.current_step)&&data.current_step>=0)
    return [['plan',boundedText(data.steps[data.current_step])]];
  if(event==='tool_call')return [['tool',publicTools.get(data.name)??'']];
  return [];
}

function recordPublicUpdate(trace,event,offset) {
  if(!Number.isSafeInteger(offset)||offset<0)return;
  const updates=trace.publicUpdates, offsetOf=item=>Number.parseInt(item.key.slice(6),10);
  if(updates.length>=maxPublicUpdates&&offset<offsetOf(updates[0]))return;
  const round=Number.isSafeInteger(event.data.round)&&event.data.round>=0?event.data.round:null;
  for(const [kind,text] of publicUpdates(trace,event)){
    if(!text)continue;
    const key='trace:'+offset+':'+kind;
    if(updates.some(item=>item.key===key))continue;
    const index=updates.findIndex(item=>offsetOf(item)>offset);
    updates.splice(index<0?updates.length:index,0,{key,round,kind,text});
    if(updates.length>maxPublicUpdates)updates.shift();
  }
}

export function createTraceEvidence(){
  return {start:null,settings:{},mode:null,kind:null,provider:null,harness:null,baseline:null,latest:null,end:null,limit:null,serverDate:null,
    samples:new Map(),publicUpdates:[],tail:null,history:0,total:null,truncated:false};
}

export function recordTraceEvidence(trace,event,offset){
  const data=event?.data;
  if(!data)return;
  if(publicEvents.has(event.event)){recordPublicUpdate(trace,event,offset);return;}
  if(!recorded.has(event.event))return;
  const stamp=Date.parse(event.timestamp);
  if(event.event==='start'){
    trace.start=Date.parse(data.started_at??event.timestamp);
    trace.mode=data.harness_mode;trace.kind=data.kind;trace.settings=data.settings||{};
    trace.provider=data.provider;trace.harness=data.harness;
  }else if(event.event==='round_start'){
    if(data.round===1&&data.before){
      trace.baseline=finiteNumber(data.before.time);
      if(data.before.evaluation_valid===true)remember(trace,sample(data.before.evaluation,0,stamp),0);
    }
  }else if(event.event==='round_end'){
    const after=data.after,round=finiteNumber(data.round);
    if(!after||round===null)return;
    if(!trace.latest||round>=trace.latest.round){
      trace.latest={round,sim:finiteNumber(after.time),clock:after.clock_mode,stamp};
    }
    if(after.evaluation_valid===true)remember(trace,sample(after.evaluation,round,stamp),round);
  }else if(event.event==='finish'){
    trace.end=Number.isFinite(stamp)?stamp:trace.end;
    const messages={
      '已达到自主工具交互次数上限。':'control','已达到轮数上限，环境未确认任务完成。':'control',
      '已达到本次任务的环境步数上限。':'control','已达到本次任务的仿真时间上限。':'simulation',
      '已达到仿真时间上限。':'simulation','单任务墙钟预算已耗尽。':'wall',
    };
    if(data.status==='limit'&&Object.hasOwn(messages,data.message))trace.limit=messages[data.message];
  }
}

export function fallbackEvidence(job,item,trace,active,full=false){
  const spec=job.frozen_plan?.spec??job.spec??{},settings=trace.settings;
  const kind=trace.mode==='autonomous'?'tool_interactions':trace.kind==='policy'?'chunks':trace.kind==='agent'?'rounds':null;
  const plannedControl=positive(spec.max_steps);
  const actualControl=kind==='chunks'?positive(settings.max_chunks):positive(settings.max_rounds);
  const hasPhysicsClock=trace.latest?.clock!=='turn_based';
  const sim=hasPhysicsClock&&trace.latest?.sim!=null&&trace.baseline!==null?Math.max(0,trace.latest.sim-trace.baseline):null;
  const observedRound=finiteNumber(item.round);
  const used=kind===null?null:Math.max(observedRound??-1,trace.latest?.round??-1);
  const wallLimit=positive(spec.max_wall_time_s);
  const wallFinished=item.limit_reached==='max_wall_time'||trace.limit==='wall';
  const wallRunning=active&&item.status==='running'&&Number.isFinite(trace.start)&&trace.end===null;
  const wall=wallFinished?wallLimit:seconds(trace.end,trace.start)??(wallRunning?seconds(trace.serverDate??trace.latest?.stamp,trace.start):null);
  const entries=[...trace.samples.values()];
  if(item.initial_evaluation&&!trace.samples.has(0)){
    const initial=sample(item.initial_evaluation,0,trace.start);
    if(initial)entries.push(initial);
  }
  if(!active&&item.evaluation_valid===true){
    const finalRound=observedRound??trace.latest?.round??null;
    const final=sample(item.evaluation,finalRound,trace.end);
    if(final){const same=entries.findIndex(entry=>entry.round===finalRound);if(same>=0)entries[same]=final;else entries.push(final);}
  }
  const samples=entries.filter(entry=>!entry.task||!item.task_id||entry.task===item.task_id)
    .sort((a,b)=>(a.round??Infinity)-(b.round??Infinity)||(a.stamp??0)-(b.stamp??0))
    .map(({stamp,task,...evidence})=>({...evidence,elapsed_s:seconds(stamp,trace.start)}));
  return {budgets:{control:{used:used>=0&&kind!==null?used:null,limit:actualControl!==null&&plannedControl!==null?Math.min(actualControl,plannedControl):actualControl??plannedControl,unit:kind},
    simulation:{used:sim,limit:hasPhysicsClock?(positive(settings.max_sim_time_s)??positive(spec.max_sim_time_s)):null,unit:'seconds'},
    wall:{used:wall,limit:wallLimit,unit:'seconds',approximate:wall!==null&&!wallFinished},wall_running:wallRunning,
    limit_reached:wallFinished?'wall':trace.limit},
    acceptance:{samples,partial:trace.truncated||Boolean(item.run_id&&(!full||trace.total===null||trace.history<trace.total))},
    publicUpdates:[...trace.publicUpdates]};
}

function scan(trace,bytes,start,discardFirst){
  let previous=0;
  if(discardFirst){const end=bytes.indexOf(10);if(end<0)return {next:start+bytes.length,skip:true};previous=end+1;}
  while(previous<bytes.length){
    const end=bytes.indexOf(10,previous);
    if(end<0)break;
    // Skip image/sensor payloads; project a handful of public event fields. The run writer
    // serializes the top-level event name immediately after its timestamp.
    const header=decoder.decode(bytes.subarray(previous,Math.min(end,previous+160)));
    const kind=header.match(/^[{][^\n]*?"event"\s*:\s*"([a-z_]+)"/)?.[1];
    if(recorded.has(kind)||publicEvents.has(kind)){
      try{recordTraceEvidence(trace,JSON.parse(decoder.decode(bytes.subarray(previous,end))),start+previous);}catch{trace.truncated=true;}
    }
    previous=end+1;
  }
  if(!previous&&bytes.length>=tailSize){trace.truncated=true;return {next:start+bytes.length,skip:true};}
  return {next:start+previous,skip:false};
}

async function range(fetch,run,header,signal){
  const response=await fetch(`/api/runs/${encodeURIComponent(run)}/download`,{headers:{Range:header},cache:'no-store',signal});
  const date=Date.parse(response.headers.get('date'));
  const value=response.headers.get('content-range');
  if(response.status===416)return {date,total:Number(value?.match(/^bytes \*\/(\d+)$/)?.[1])};
  const match=response.status===206&&value?.match(/^bytes (\d+)-(\d+)\/(\d+)$/);
  if(!match){await response.body?.cancel();throw Error('运行日志范围不可用');}
  const start=Number(match[1]),end=Number(match[2]),total=Number(match[3]);
  if(end-start>=historyChunk){await response.body?.cancel();throw Error('运行日志范围超过限制');}
  const bytes=new Uint8Array(await response.arrayBuffer());
  if(bytes.length!==end-start+1)throw Error('运行日志范围与响应不一致');
  return {start,total,date,bytes};
}

export async function refreshTraceTail(fetch,run,trace,signal){
  if(trace.history===0){
    const prefix=await range(fetch,run,`bytes=0-${tailSize-1}`,signal);
    if(prefix.bytes){
      const parsed=scan(trace,prefix.bytes,0,false);
      trace.history=parsed.next;trace.historySkip=parsed.skip;trace.total=prefix.total;
      if(prefix.total<=prefix.bytes.length){
        trace.tail=parsed.next;trace.tailSkip=parsed.skip;trace.serverDate=prefix.date;return;
      }
    }
  }
  const suffix=trace.tail===null?`bytes=-${tailSize}`:`bytes=${trace.tail}-${trace.tail+tailSize-1}`;
  const latest=await range(fetch,run,suffix,signal);
  if(Number.isFinite(latest.date))trace.serverDate=latest.date;
  if(Number.isFinite(latest.total))trace.total=latest.total;
  if(latest.bytes){
    const decoded=scan(trace,latest.bytes,latest.start,trace.tail===null?latest.start>0:trace.tailSkip);
    trace.tail=decoded.next;trace.tailSkip=decoded.skip;
  }
}

export async function backfillTrace(fetch,run,trace,signal,onPage){
  const goal=trace.total;
  while(!signal.aborted&&Number.isFinite(goal)&&trace.history<goal){
    const response=await range(fetch,run,`bytes=${trace.history}-${Math.min(goal-1,trace.history+historyChunk-1)}`,signal);
    if(!response.bytes)return;
    const parsed=scan(trace,response.bytes,response.start,trace.historySkip===true);
    if(parsed.next===trace.history)return;
    trace.history=parsed.next;trace.historySkip=parsed.skip;
    if(onPage()===false)return;
  }
}
