let view=null,operation=null,requested=null,receivedAt=0;
const cancelAttempts=new Map();
let messageHome=null,loadingMessage=null;
function placeLoadingMessage(){
  if(!loadingMessage||!messageHome)return;
  const inDetails=['running','waiting','unconfirmed'].includes(operation?.status)&&!loadingMessage.classList.contains('error');
  if(inDetails){const details=view.querySelector('.loading-details');if(loadingMessage.parentElement!==details)details.append(loadingMessage);}
  else {
    const feedback=document.querySelector('.tieract-context-feedback');
    const catalogBusy=!operation&&document.querySelector('#simulator-card')?.getAttribute('aria-busy')==='true';
    if(feedback&&(loadingMessage.classList.contains('error')||catalogBusy)){if(loadingMessage.parentElement!==feedback)feedback.append(loadingMessage);}
    else if(loadingMessage.previousSibling!==messageHome)messageHome.after(loadingMessage);
  }
}
const labels={queued:'等待加载',backend:'仿真服务处理中',dependencies:'检查依赖',runtime:'启动运行时',scene:'加载机器人与场景',frame:'获取首帧',validation:'核验状态与画面',commit:'发布场景',succeeded:'加载完成',failed:'加载失败',waiting:'正在核对加载结果'};

export function initLoadingProgress({request,getState,cancelWait}){
  const context=document.querySelector('#tieract-context');
  if(!context||view)return;
  view=document.createElement('section');view.id='loading-progress';view.className='loading-progress';view.hidden=true;
  view.setAttribute('aria-label','环境加载');
  view.innerHTML='<div class="loading-line"><strong class="loading-label" role="status" aria-live="polite"></strong><time class="loading-elapsed"></time><button type="button" class="secondary loading-retry" hidden>重试加载</button><button type="button" class="secondary loading-cancel" hidden>取消等待</button></div><div class="loading-meter" role="progressbar" aria-valuemin="0" aria-valuemax="100"><span></span></div><p class="loading-reason" role="status" hidden></p><details class="loading-details"><summary>加载详情</summary><p class="loading-target"></p><ol class="loading-stages" aria-label="已报告阶段"></ol></details><p class="loading-error" role="alert" tabindex="0" hidden></p>';
  context.append(view);
  loadingMessage=document.querySelector('#simulator-message');
  if(loadingMessage){messageHome=document.createComment('environment message home');loadingMessage.before(messageHome);new MutationObserver(placeLoadingMessage).observe(loadingMessage,{attributes:true,attributeFilter:['class']});}
  const card=document.querySelector('#simulator-card');
  if(card)new MutationObserver(placeLoadingMessage).observe(card,{attributes:true,attributeFilter:['aria-busy']});
  placeLoadingMessage();
  window.addEventListener('tieract-loading',event=>{
    requested=event.detail;
    if(operation?.id===requested.id&&operation.status==='waiting')return;
    if(operation?.id===requested.id&&operation.status==='running'&&requested.status==='running')return;
    if(operation?.id===requested.id&&operation.status==='running'&&requested.status==='unconfirmed')return;
    operation=requested;receivedAt=Date.now();draw();
  });
  view.querySelector('.loading-retry').addEventListener('click',async()=>{
    const current=getState();
    if(operation?.status!=='failed'||current?.backend_switching||current?.resource_wait?.status==='waiting'||current?.workspace?.queue?.status==='waiting')return;
    if(operation.action==='workspace'){
      const button=view.querySelector('button');if(button.disabled)return;button.disabled=true;
      try{await request('/api/session/retry',{});}catch(error){operation.error=error.message;draw();}
      finally{button.disabled=false;}
      return;
    }
    const payload=requested?.id===operation.id?requested.payload:operation.action==='backend_select'||operation.action==='startup'
      ?{engine_id:operation.target?.engine_id||current?.backend?.engine_id}
      :{action:operation.action,...operation.target};
    const path=requested?.id===operation.id?requested.path:payload.engine_id&&!payload.action?'/api/simulators/select':'/api/command';
    try{await request(path,payload,{before:current});}catch{/* original failure is shown by the request event */}
  });
  view.querySelector('.loading-cancel').addEventListener('click',async()=>{
    const current=getState(),wait=current?.resource_wait,id=wait?.request_id;
    if(!cancelWait||wait?.status!=='waiting'||!id||wait.cancel_requested||cancelAttempts.has(id))return;
    const attempt={message:'正在提交取消请求…'};cancelAttempts.set(id,attempt);draw();
    try{
      const result=await cancelWait(id,{onState:renderLoadingProgress,onPending:message=>{attempt.message=message;draw();}});
      if(result.operation)renderLoadingProgress({load_operation:result.operation});
      if(result.launch_won){attempt.message='已进入加载阶段，无法取消等待。';draw();}
    }catch(error){attempt.message=error.unconfirmed?'取消结果尚未确认，正在等待状态更新。':'取消请求未完成。';attempt.error=error.diagnostic||error.message;draw();}
  });
  setInterval(()=>{if(['running','waiting'].includes(operation?.status))drawTime();},1000);
}

function drawTime(){
  if(!view||!operation)return;
  const elapsed=(operation.elapsed_s||0)+(['running','waiting'].includes(operation.status)?(Date.now()-receivedAt)/1000:0);
  view.querySelector('time').textContent=`已用 ${Math.max(0,elapsed).toFixed(0)} 秒`;
}
function draw(){
  if(!view||!operation)return;
  // Completed evidence remains available with environment configuration;
  // only an active load or unresolved failure occupies the main status strip.
  const targetRegion=document.querySelector(operation.status==='succeeded'?'#studio-library':'#tieract-context');
  if(targetRegion&&view.parentElement!==targetRegion)targetRegion.append(view);
  view.hidden=false;view.dataset.status=operation.status;
  view.setAttribute('aria-busy',String(['running','waiting'].includes(operation.status)));
  const cancelled=['cancelled','canceled'].includes(operation.status)||(operation.status==='failed'&&(operation.cancelled||operation.resource_cancel_requested));
  view.querySelector('.loading-label').textContent=cancelled?'已取消等待':operation.status==='succeeded'?'环境已就绪':operation.status==='failed'?'加载失败':['interrupted','aborted'].includes(operation.status)?'加载已中断':operation.stage==='succeeded'?'正在核对加载结果':operation.label||labels[operation.stage]||'正在加载';
  const meter=view.querySelector('.loading-meter');
  // Stages report what is happening, not a measured fraction of total work.
  const complete=operation.status==='succeeded';
  const stopped=['failed','cancelled','canceled','interrupted','aborted'].includes(operation.status);
  meter.hidden=stopped;
  meter.dataset.mode=complete?'determinate':stopped?'stopped':'indeterminate';
  meter.setAttribute('aria-label','环境加载');
  if(complete)meter.setAttribute('aria-valuenow','100');
  else meter.removeAttribute('aria-valuenow');
  meter.setAttribute('aria-valuetext',complete?'加载已完成':stopped?'加载已结束，未完成':`${view.querySelector('.loading-label').textContent}，完成进度未知`);
  // 38% is only the existing animated sweep's width, never a completion value.
  // Leaving indeterminate mode also removes its CSS animation after failure/cancel.
  meter.querySelector('span').style.width=complete?'100%':stopped?'0%':'38%';
  const target=operation.target||requested?.payload||{};
  view.querySelector('.loading-target').textContent=operation.status==='succeeded'?'':[target.engine_id,target.model,target.scene_id,target.task_id].filter(Boolean).filter((value,index,all)=>all.indexOf(value)===index).join(' / ');
  const attempt=cancelAttempts.get(operation.id);
  const reason=view.querySelector('.loading-reason');
  reason.textContent=[operation.reason,Number.isFinite(operation.position)?`队列位置 ${operation.position}`:'',operation.status==='waiting'?(attempt?.message|| (operation.cancel_requested?'已请求取消，正在核对结果。':'')):''].filter(Boolean).join(' / ');reason.hidden=!reason.textContent;
  const error=view.querySelector('.loading-error');error.textContent=[operation.error,operation.status==='waiting'?attempt?.error:''].filter(Boolean).join('\n');error.hidden=!error.textContent;
  view.querySelector('.loading-retry').hidden=operation.status!=='failed';
  const cancel=view.querySelector('.loading-cancel');cancel.hidden=operation.stage!=='resource_wait'||operation.status!=='waiting';cancel.disabled=!!(attempt||operation.cancel_requested);
  cancel.textContent=cancel.disabled?'等待取消结果':'取消等待';
  const list=view.querySelector('ol');list.replaceChildren();
  for(const entry of operation.history||[]){
    const item=document.createElement('li');item.textContent=labels[entry.stage]||entry.stage;list.append(item);
  }
  list.hidden=!list.children.length;placeLoadingMessage();drawTime();
}

const STORAGE_FULL='工作区存储容量已满，已有记录保留。';
function storageFullMessage(state){
  const texts=[state?.error,state?.workspace?.error,state?.workspace?.queue?.reason,state?.resource_wait?.reason,state?.load_operation?.error];
  return texts.find(value=>typeof value==='string'&&(value===STORAGE_FULL||value.includes('存储容量已满')||value.includes('磁盘保留空间不足')))||'';
}

export function renderLoadingProgress(state){
  const terminal=storageFullMessage(state);
  if(terminal){
    operation={id:'workspace-storage',action:'workspace',status:'failed',stage:'failed',label:'加载失败',error:terminal.includes('磁盘保留空间不足')?terminal:STORAGE_FULL,elapsed_s:0};
    receivedAt=Date.now();draw();return;
  }
  const wait=state?.resource_wait?.status==='waiting'?state.resource_wait:null;
  const queue=state?.workspace?.queue?.status==='waiting'?state.workspace.queue:null;
  if(wait||queue){
    const value=wait||queue;
    operation={...value,id:wait?.request_id||'workspace-queue',action:wait?'resource':'workspace',status:'waiting',stage:wait?'resource_wait':'workspace_wait',label:wait?'等待仿真资源':'等待工作区资源'};
    receivedAt=Date.now();draw();return;
  }
  const next=state?.load_operation;
  if(!next){
    if(operation?.status==='waiting'){
      if(operation.stage==='workspace_wait'&&state?.ready){view.hidden=true;operation=null;placeLoadingMessage();}
      else{operation={...operation,status:'unconfirmed',stage:'waiting',label:'正在核对请求结果'};draw();}
    }
    return;
  }
  if(requested&&next.id!==requested.id&&next.started_at<requested.started_at)return;
  operation=next;receivedAt=Date.now();draw();
}
