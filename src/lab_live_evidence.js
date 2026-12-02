import {labJobFor} from './lab_job_state.js';
import {backfillTrace,createTraceEvidence,fallbackEvidence,refreshTraceTail} from './lab_trace_evidence.js';

const snapshots=new WeakMap();
const stateKey=(jobId,index,previous)=>`${jobId}:${index}:${previous??'current'}`;
const activeStatuses=new Set(['loading','running','cancelling','waiting_resource']);
const activeJobStatuses=new Set([...activeStatuses,'queued','submitting','unconfirmed']);
const validRun=id=>typeof id==='string'&&/^\d{8}T\d{6}-[a-f0-9]+$/.test(id);
const activeAttemptIndex=job=>job?.kind==='evaluation'&&activeJobStatuses.has(job.status)
  ?job.attempts?.findIndex(item=>activeStatuses.has(item.status))??-1:-1;

export function liveEvalEvidenceFor(doc,jobId,index,previous=null){
  return snapshots.get(doc)?.get(stateKey(jobId,index,previous))??null;
}

export function installLiveEvalEvidence(doc,host,fetch){
  const states=new Map(),stored=new Map();snapshots.set(doc,stored);
  let selected=null,timer=null,routeAvailable=null,lifecycleKey=null;
  const liveEvidenceSupported=job=>job?.features?.live_evidence===true||doc.defaultView?.__TIERACT_FEATURES__?.live_evidence===true;
  const notify=(entry,status,data)=>{
    const {job,index,previous,item,key}=entry;
    const current=stored.get(key);
    const next={jobId:job.id,index,previous,runId:item.run_id??null,status,
      budgets:data?.budgets??current?.budgets,acceptance:data?.acceptance??current?.acceptance,
      publicUpdates:entry.overview?(data?.publicUpdates??current?.publicUpdates??[]):[]};
    const fingerprint=JSON.stringify(next);
    if(entry.fingerprint===fingerprint)return;
    entry.fingerprint=fingerprint;stored.set(key,next);
    doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:lab-live-evidence',{detail:next}));
  };

  function refresh(entry){
    if(entry.controller||!validRun(entry.item.run_id))return;
    const controller=new AbortController();entry.controller=controller;
    const {job,index,previous}=entry,runId=entry.item.run_id,startedActive=entry.active;
    const signal=controller.signal;
    const current=()=>{
      const latest=labJobFor(doc);
      const attempt=latest?.id===job.id?latest.attempts?.[index]:null;
      const item=previous===null?attempt:attempt?.previous_attempts?.[previous];
      return !signal.aborted&&item?.run_id===runId;
    };
    const read=async()=>{
      const boundedFetch=(path,options)=>fetch(path,{...options,signal:AbortSignal.any([options.signal,AbortSignal.timeout(8000)])});
      if(routeAvailable!==false&&liveEvidenceSupported(entry.job)){
        const query=previous===null?'':`?previous=${previous}`;
        const res=await fetch(`/api/lab/records/jobs/${encodeURIComponent(job.id)}/attempts/${index}/live-evidence${query}`,
          {cache:'no-store',signal:AbortSignal.any([signal,AbortSignal.timeout(8000)])});
        if(!current())return;
        if(res.status===404){
          const missing=await res.json().catch(()=>null);
          if(missing?.detail==='Not Found')routeAvailable=false;
        }
        else{
          if(!res.ok)throw Error(`读取验收记录失败（${res.status}）`);
          const data=await res.json();
          if(!data?.budgets||!Array.isArray(data.acceptance?.samples))throw Error('验收记录格式无效');
          routeAvailable=true;
          if(data.run_id==null||data.run_id===runId){
            if(data.budgets.wall?.source==='controller_elapsed')data.budgets.wall.approximate=true;
            if(data.acceptance.incomplete||data.acceptance.sampled)data.acceptance.partial=true;
            if(current())notify(entry,'ready',data);
            if(current()&&entry.overview){
              await refreshTraceTail(boundedFetch,runId,entry.trace,signal).catch(()=>{});
              if(current())notify(entry,'ready',{...data,publicUpdates:fallbackEvidence(entry.job,entry.item,entry.trace,entry.active).publicUpdates});
            }
            return;
          }
        }
      }
      if(!current())return;
      const emit=()=>{if(current())notify(entry,'ready',fallbackEvidence(entry.job,entry.item,entry.trace,entry.active,entry.full));};
      await refreshTraceTail(boundedFetch,runId,entry.trace,signal);
      emit();
      if(entry.full&&current())await backfillTrace(boundedFetch,runId,entry.trace,signal,()=>{emit();return entry.full&&current();});
    };
    void read().then(()=>{if(current()){entry.readFull=entry.full;entry.readTerminal=!startedActive;}})
      .catch(()=>{if(current())notify(entry,'error',null);})
      .finally(()=>{if(entry.controller===controller)entry.controller=null;});
  }

  function sync(){
    const job=labJobFor(doc),targets=new Map();
    const currentIndex=activeAttemptIndex(job);
    lifecycleKey=JSON.stringify([job?.id,currentIndex,job?.attempts?.[currentIndex]?.run_id]);
    if(!doc.hidden&&!host.closest('[hidden]')&&job?.kind==='evaluation'&&Array.isArray(job.attempts)){
      const progress=doc.getElementById('monitor-panel-progress');
      if(currentIndex>=0&&!progress?.closest('[hidden]'))targets.set(stateKey(job.id,currentIndex,null),{index:currentIndex,previous:null,full:false,overview:true});
      if(selected?.jobId===job.id&&job.attempts[selected.index]){
        const root=job.attempts[selected.index];
        const previous=selected.runId&&selected.runId!==root.run_id?root.previous_attempts?.findIndex(item=>item.run_id===selected.runId):-1;
        if(!selected.runId||selected.runId===root.run_id||previous>=0){
          const historical=previous>=0?previous:null;
          const key=stateKey(job.id,selected.index,historical);
          targets.set(key,{index:selected.index,previous:historical,full:true,overview:targets.get(key)?.overview??false});
        }
      }
    }

    for(const [key,entry] of states){if(!targets.has(key))entry.controller?.abort();}
    for(const [key,target] of targets){
      const {index,previous,full,overview}=target,root=job.attempts[index];
      const item=previous===null?root:{task_id:root.task_id,method_id:root.method_id,...root.previous_attempts[previous]};
      const active=previous===null&&index===currentIndex;
      let entry=states.get(key);
      if(entry?.item.run_id!==item.run_id||!entry){
        entry?.controller?.abort();stored.delete(key);
        entry={key,job,index,previous,item,active,full,overview,trace:createTraceEvidence(),readFull:false,readTerminal:false};
        states.set(key,entry);
        notify(entry,validRun(item.run_id)?'loading':'ready',fallbackEvidence(job,item,entry.trace,active,full));
      }else Object.assign(entry,{job,item,active,full,overview});
      if((active||!entry.readTerminal||(full&&!entry.readFull))&&validRun(item.run_id))refresh(entry);
    }
    for(const key of states.keys()){
      if(states.size<=12)break;
      if(!targets.has(key)){states.delete(key);stored.delete(key);}
    }
    if(timer!==null)doc.defaultView.clearTimeout(timer);
    timer=targets.size?doc.defaultView.setTimeout(sync,currentIndex>=0?2500:5000):null;
  }

  const schedule=()=>{if(timer===null)timer=doc.defaultView.setTimeout(sync,0);};
  const onJob=()=>{
    const job=labJobFor(doc),index=activeAttemptIndex(job);
    if(lifecycleKey===JSON.stringify([job?.id,index,job?.attempts?.[index]?.run_id]))return schedule();
    if(timer!==null)doc.defaultView.clearTimeout(timer);
    timer=doc.defaultView.setTimeout(sync,0);
  };
  const onInspect=event=>{selected={...event.detail,jobId:labJobFor(doc)?.id};sync();};
  const onClose=()=>{selected=null;sync();};
  doc.addEventListener('tieract:lab-job-state',onJob);
  doc.addEventListener('tieract:inspect-attempt',onInspect);
  doc.addEventListener('tieract:close-attempt',onClose);
  doc.addEventListener('visibilitychange',sync);
  const tabs=event=>{if(event.target?.closest('.monitor-sections [role=tab]'))sync();};
  host.addEventListener('click',tabs);
  const win=doc.defaultView;
  win.addEventListener('pagehide',()=>{
    if(timer!==null)win.clearTimeout(timer);timer=null;
    for(const entry of states.values())entry.controller?.abort();
  });
  win.addEventListener('pageshow',schedule);
  sync();
}
