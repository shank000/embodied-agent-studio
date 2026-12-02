import {workspaceFetch as fetch} from './connection_state.js';
// Native scene initialization can outlive a public proxy's response deadline.
// Reconcile an uncertain response with server state; never repeat a mutation.
const uncertainStatuses=new Set([408,502,504,520,522,524]);

async function transitionJSON(response){
  let body;
  try{body=await response.json();}
  catch{
    const error=new Error(`仿真服务返回 ${response.status}，未提供有效响应。`);
    error.status=response.status;error.unconfirmed=true;throw error;
  }
  if(!response.ok){
    const detail=body?.detail||body?.error||body?.message;
    const error=new Error(typeof detail==='string'?detail:detail?.message||`仿真服务返回 ${response.status}。`);
    error.status=response.status;
    error.cancelled=detail?.cancelled===true||body?.cancelled===true;
    error.requestId=detail?.request_id||body?.request_id;
    error.diagnostic=typeof detail==='string'?detail:detail?JSON.stringify(detail,null,2):error.message;
    error.unconfirmed=uncertainStatuses.has(response.status);throw error;
  }
  return body;
}

const waitForState=()=>new Promise(resolve=>setTimeout(resolve,2000));
const queueBudgetMs=1800000,initializationBudgetMs=660000;
export const isResourceWaiting=state=>state?.resource_wait?.status==='waiting'||state?.workspace?.queue?.status==='waiting';
const wasCancelled=operation=>operation?.status==='failed'&&!!(operation.cancelled||operation.resource_cancel_requested);
function operationError(operation){
  const error=new Error(operation.error||'服务器加载失败。');error.status=wasCancelled(operation)?409:400;
  error.cancelled=wasCancelled(operation);error.diagnostic=error.message;return error;
}

async function performSimulationRequest(path,payload,{before,onPending,requestId}={}){
  const transition=path==='/api/simulators/select'||['load','scene','reset'].includes(payload.action);
  const initial={session:before?.session_id,generation:before?.generation,
    engine:before?.backend?.engine_id,model:before?.model,scene:before?.scene_id,seed:before?.seed};
  const started=Date.now(),target=payload.engine_id||initial.engine;
  let original;
  try{
    return await transitionJSON(await fetch(path,{method:'POST',headers:{'Content-Type':'application/json',...(requestId?{'Idempotency-Key':requestId}:{})},body:JSON.stringify(payload)}));
  }catch(error){
    error.cancelled=error.cancelled===true&&!!requestId&&error.requestId===requestId;
    const uncertain=error.unconfirmed||['TypeError','AbortError','TimeoutError'].includes(error.name);
    const cancelPending=requestId&&cancellations.has(requestId);
    if(!transition||(!uncertain&&!cancelPending)||[401,403].includes(error.status)||error.cancelled)throw error;
    original=error;
  }
  onPending?.('连接响应中断，正在核对服务器加载状态，请勿重复提交。');
  let settled=0,readFailures=0,lastState,queueMs=0,lastQueueAt=null,checked=false;
  while(!checked||Date.now()-started<initializationBudgetMs+Math.min(queueBudgetMs,queueMs)){
    let current;
    try{
      current=await transitionJSON(await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(10000)}));
      if(!current||typeof current.ready!=='boolean'||!current.backend?.engine_id)throw new Error('服务器尚未提供有效仿真状态。');
      readFailures=0;
    }catch(error){
      if([401,403].includes(error.status))throw error;
      if(++readFailures>=3)break;
      await waitForState();continue;
    }
    lastState=current;
    checked=true;
    const operation=current.load_operation;
    const resource=current.resource_wait;
    const now=Date.now();
    if(lastQueueAt!==null){queueMs+=Math.max(0,now-lastQueueAt);lastQueueAt=null;}
    if(operation?.id===requestId&&Number.isFinite(operation.resource_wait_s))queueMs=Math.max(queueMs,operation.resource_wait_s*1000);
    if(resource?.status==='waiting'&&resource.request_id===requestId){
      if(Number.isFinite(resource.elapsed_s))queueMs=Math.max(queueMs,resource.elapsed_s*1000);
      settled=0;lastQueueAt=now;
      onPending?.(resource.cancel_requested?'已请求取消，正在核对结果。':resource.reason||'等待仿真资源。');
      if(queueMs>=queueBudgetMs)break;
      await waitForState();
      // Preserve the queue allowance before the loop deadline is evaluated.
      queueMs+=Math.max(0,Date.now()-lastQueueAt);lastQueueAt=Date.now();
      continue;
    }
    if(requestId&&operation?.id===requestId&&operation.status==='failed'){
      throw operationError(operation);
    }
    if(current.backend_switching){settled=0;await waitForState();continue;}
    const changed=(initial.session&&current.session_id&&current.session_id!==initial.session)||
      (Number.isFinite(initial.generation)&&current.generation>initial.generation);
    const selectionMatches=current.backend?.engine_id===target&&(path==='/api/simulators/select'||
      ((payload.model??initial.model)===current.model&&(payload.scene_id??initial.scene)===current.scene_id&&
       (payload.seed??initial.seed)===current.seed&&(!payload.task_id||current.evaluation?.task_id===payload.task_id)));
    const confirmed=requestId&&operation?.id===requestId&&operation.status==='succeeded';
    if(current.ready===true&&(changed||confirmed)&&selectionMatches){
      return {ok:true,backend:current.backend,session_id:current.session_id,active:target,reconciled:true,
        message:'已核对服务器状态，场景加载已完成。'};
    }
    if(requestId&&operation?.id===requestId&&operation.status==='running'){
      settled=0;await waitForState();continue;
    }
    // The worker publishes the snapshot after its commit/rollback. Allow that
    // publication to settle, but do not keep waiting on an unchanged idle scene.
    if(++settled<2){await waitForState();continue;}
    let diagnostic=current.ready===false?current.error:null;
    if(!diagnostic){
      try{
        const catalog=await transitionJSON(await fetch('/api/simulators',{cache:'no-store',signal:AbortSignal.timeout(10000)}));
        const evidence=catalog.backends?.find(item=>item.id===target)?.runtime_validation;
        if(evidence?.outcome==='failed'&&Date.parse(evidence.checked_at)>=started-5000)diagnostic=evidence.error;
      }catch{ /* The original transport error remains available below. */ }
    }
    if(diagnostic){
      const error=new Error(`服务器加载失败：${diagnostic}`);
      error.status=400;error.diagnostic=error.message;throw error;
    }
    break;
  }
  const error=new Error(lastState?.resource_wait?.status==='waiting'&&lastState.resource_wait.request_id===requestId
    ?'服务器仍在等待仿真资源，尚未确认最终结果。请查看等待状态，不要重复提交。':lastState?.backend_switching
    ?'服务器仍在初始化，尚未确认最终结果。请等待状态更新，不要重复提交加载。'
    :'连接中断后未能确认加载结果。请刷新环境状态后再操作。');
  error.unconfirmed=true;
  error.diagnostic=`${error.message}\n原始响应：${original.diagnostic||original.message}`;
  throw error;
}

// Each request can submit cancellation once. A lost reply is reconciled only
// with reads; it cannot be turned into a second cancellation or a second load.
const cancellations=new Map();
export function cancelSimulationWait(requestId,{onState,onPending}={}){
  if(cancellations.has(requestId))return cancellations.get(requestId);
  const task=(async()=>{
    if(typeof requestId!=='string'||!requestId)throw new Error('缺少资源等待请求标识。');
    let original,launchWon=false;
    try{
      const result=await transitionJSON(await fetch('/api/simulators/cancel-wait',{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request_id:requestId}),signal:AbortSignal.timeout(10000)}));
      if(result.cancel_requested!==true||result.request_id!==requestId)throw new TypeError('取消响应未确认。');
      onPending?.('已请求取消，正在核对结果。');
    }catch(error){
      if(error.status===409){launchWon=true;onPending?.('已进入加载阶段，无法取消等待。');}
      else if(error.unconfirmed||['TypeError','AbortError','TimeoutError'].includes(error.name)){
        original=error;onPending?.('取消响应未确认，正在核对服务器状态。');
      }else throw error;
    }
    let failures=0;
    const deadline=Date.now()+queueBudgetMs+initializationBudgetMs;
    while(Date.now()<deadline){
      let current;
      try{
        current=await transitionJSON(await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(10000)}));
        if(!current||typeof current.ready!=='boolean')throw new Error('服务器尚未提供有效仿真状态。');
        failures=0;
      }catch(error){
        if([401,403].includes(error.status))throw error;
        original=error;if(++failures>=3)break;await waitForState();continue;
      }
      onState?.(current);
      const operation=current.load_operation;
      if(operation?.id===requestId){
        if(wasCancelled(operation))return {cancelled:true,operation};
        if(operation.status==='failed')throw operationError(operation);
        if(['running','succeeded'].includes(operation.status))return {cancelled:false,launch_won:true,operation};
      }
      if(launchWon)return {cancelled:false,launch_won:true};
      if(current.resource_wait?.request_id!==requestId||current.resource_wait.status!=='waiting')break;
      await waitForState();
    }
    const error=new Error('取消结果尚未确认，请等待状态更新；不会重复提交取消。');
    error.unconfirmed=true;error.diagnostic=original?`${error.message}\n原始响应：${original.diagnostic||original.message}`:error.message;throw error;
  })();
  cancellations.set(requestId,task);return task;
}

let pendingLoad=null,requestSequence=0;
export const isSimulationLoading=()=>pendingLoad!==null;
const announce=value=>{
  if(typeof window!=='undefined'&&typeof window.dispatchEvent==='function'&&typeof CustomEvent==='function'){
    window.dispatchEvent(new CustomEvent('tieract-loading',{detail:value}));
  }
};
export async function simulationRequest(path,payload,options={}){
  const transition=path==='/api/simulators/select'||['load','scene','reset'].includes(payload.action);
  if(!transition)return performSimulationRequest(path,payload,options);
  if(pendingLoad)throw new Error('已有加载请求正在处理，请等待当前结果。');
  const requestId=globalThis.crypto?.randomUUID?.()||`${Date.now()}-${++requestSequence}`;
  const entry={id:requestId,path,payload:{...payload},started_at:Date.now()/1000,status:'running',stage:'queued',label:'已提交加载',elapsed_s:0};
  pendingLoad=entry;announce(entry);
  try{
    const result=await performSimulationRequest(path,payload,{...options,requestId});
    announce({...entry,status:'succeeded',stage:'succeeded',label:'加载完成',elapsed_s:Date.now()/1000-entry.started_at});
    return result;
  }catch(error){
    announce({...entry,status:error.unconfirmed?'unconfirmed':'failed',stage:error.unconfirmed?'waiting':'failed',label:error.cancelled?'已取消等待':error.unconfirmed?'正在核对加载结果':'加载失败',cancelled:!!error.cancelled,error:error.diagnostic||error.message,elapsed_s:Date.now()/1000-entry.started_at});
    throw error;
  }finally{pendingLoad=null;}
}
