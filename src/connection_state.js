import {stateRequestId,validStateRequestId,stateErrorMessage,stateFailureKind,stateResponseTiming} from './state_diagnostics.js';
// State reads and UI interlocks only. Never retries or queues a mutation.
export const STATE_TIMEOUT_MS=10000;
export const STATE_INTERVAL_MS=5000;
export const HIDDEN_STATE_INTERVAL_MS=15000;
let writePhase='confirmed';
export function setConnectionPhase(phase){writePhase=phase;}
const stopPaths=new Set(['/api/agent/stop','/api/policy/stop','/api/comparison/stop',
  '/api/research/stop','/api/research/experiments/stop','/api/harnesspai/stop','/api/robot-harness/stop',
  '/api/benchmarks/robodojo/stop','/api/benchmarks/behavior/stop','/api/repair/stop','/api/simulators/cancel-wait']);
const stopPathPatterns=[
  /^\/api\/lab\/jobs\/[^/]+\/stop$/,
  /^\/api\/lab\/vla\/jobs\/[^/]+\/cancel$/,
  /^\/api\/lab\/training-workspace\/projects\/[^/]+\/jobs\/[^/]+\/cancel$/,
  /^\/api\/robot-harness\/workbench\/[^/]+\/stop$/,
];

export function isStopRequest(path,body){
  if(stopPaths.has(path)||stopPathPatterns.some(pattern=>pattern.test(path)))return true;
  if(path!=='/api/command')return false;
  try{return JSON.parse(body).action==='stop';}catch{return false;}
}
export function assertWriteAllowed(path,{method='GET',body}={}){
  if(['GET','HEAD','OPTIONS'].includes(method.toUpperCase())||writePhase==='confirmed')return;
  if(method.toUpperCase()==='POST'&&isStopRequest(path,body))return;
  throw new Error(writePhase==='unauthorized'?'登录已失效，请重新登录。':writePhase==='forbidden'
    ?'当前身份无访问权限。':'工作区状态尚未确认，操作未提交；停止操作仍可用。');
}
export function workspaceFetch(input,init={}){
  const path=new URL(typeof input==='string'?input:input.url,globalThis.location?.origin||'http://localhost').pathname;
  assertWriteAllowed(path,{method:init.method||input?.method||'GET',body:init.body});
  return globalThis.fetch(input,init);
}

export function createStatePoller({read,onState,onUnavailable,onRenderError,onDiagnostic,makeRequestId=stateRequestId,
  clock=Date.now,schedule=setTimeout,unschedule=clearTimeout,hidden=()=>false,canPoll=()=>true,
  timeoutSignal=ms=>AbortSignal.timeout(ms)}={}){
  let inFlight=null,timer=null,running=false,failures=0,lastConfirmedAt=null;
  let phase='initial',lastRequest=null,lastEtag=null,lastState=null;
  const notifyRender=error=>{
    phase='render_error';
    onRenderError?.({phase,error:error?.message||String(error),lastConfirmedAt});
  };
  async function run(){
    let next,requestPhase='headers',httpStatus=null,responseTiming={};
    const started=clock();let requestId='';
    try{requestId=validStateRequestId(makeRequestId());}catch{}
    const report=(outcome,error)=>{
      lastRequest=Object.freeze({requestId,...responseTiming,outcome,requestPhase,
        httpStatus,elapsedMs:Math.max(0,Math.min(86400000,Math.round(clock()-started))),
        failureKind:error?stateFailureKind(error):null});
      try{onDiagnostic?.(lastRequest);}catch{}
    };
    try{
      const headers={};
      if(requestId)headers['X-TierAct-Request-Id']=requestId;
      if(lastEtag&&lastState)headers['If-None-Match']=lastEtag;
      const response=await read({cache:'no-store',signal:timeoutSignal(STATE_TIMEOUT_MS),
        ...(Object.keys(headers).length?{headers}:{})});
      requestPhase='body';httpStatus=response.status||null;responseTiming=stateResponseTiming(response);
      if(response.status===304&&lastState){
        const nextEtag=response.headers?.get?.('etag');
        if(nextEtag)lastEtag=nextEtag;
        next=lastState;
      }else{
        if(!response.ok){
          if(response.status===401||response.status===403){lastEtag=null;lastState=null;}
          if(response.status===304)lastEtag=null;
          let detail='';try{const body=await response.json();if(typeof body?.detail==='string')detail=body.detail;}catch{}
          const error=new Error(detail||`状态读取 HTTP ${response.status}`);error.status=response.status;throw error;
        }
        next=await response.json();
        if(!next||typeof next.ready!=='boolean')throw new Error('服务未返回有效的工作区状态。');
        const nextEtag=response.headers?.get?.('etag');
        lastEtag=nextEtag||null;lastState=next;
      }
    }catch(error){
      report('failed',error);failures++;
      const timedOut=error?.name==='TimeoutError'||error?.message==='signal timed out';
      phase=error.status===401?'unauthorized':error.status===403?'forbidden'
        :timedOut?'timeout':lastConfirmedAt!==null&&failures<3?'uncertain':'offline';
      try{onUnavailable?.({phase,failures,status:error.status,lastConfirmedAt,
        error:stateErrorMessage(error),diagnostic:lastRequest});}catch(renderError){notifyRender(renderError);}
      return;
    }
    report('complete');failures=0;lastConfirmedAt=clock();phase='confirmed';
    // A successful read is not a guarantee that every UI renderer succeeded.
    try{await onState?.(next,{phase,lastConfirmedAt,notModified:httpStatus===304});}catch(error){notifyRender(error);}
  }
  function arm(){
    if(!running)return;
    // Read-only status recovery. Never retries or queues a mutation.
    if(timer!==null)unschedule(timer);
    const recoveryDelay=phase==='timeout'?Math.min(60000,15000*2**Math.min(2,Math.max(0,failures-1))):STATE_INTERVAL_MS;
    const delay=phase==='unauthorized'||phase==='forbidden'?30000:Math.max(recoveryDelay,hidden()?HIDDEN_STATE_INTERVAL_MS:0);
    timer=schedule(()=>{timer=null;if(canPoll())poll();else arm();},delay);
  }
  function poll(){
    if(inFlight)return inFlight;
    if(timer!==null){unschedule(timer);timer=null;}
    inFlight=run().finally(()=>{inFlight=null;arm();});
    return inFlight;
  }
  return {poll,start(){if(!running){running=true;return poll();}return inFlight;},
    stop(){running=false;if(timer!==null)unschedule(timer);timer=null;},
    status:()=>({phase,failures,lastConfirmedAt,pending:inFlight!==null,lastRequest})};
}
