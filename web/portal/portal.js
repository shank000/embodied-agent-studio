'use strict';
import {createPresenceTab} from './presence_tab.js';
import {recordDisplayName} from './record_display.js';
const $ = selector => document.querySelector(selector);
const page = document.body.dataset.portal;
const message = $('#page-message');
const node = (tag, text, className) => {const el=document.createElement(tag); if(text!==undefined)el.textContent=text;if(className)el.className=className;return el;};
const date = value => value ? new Date(typeof value==='number'?value*1000:value).toLocaleString('zh-CN',{hour12:false}) : '未记录';
const number = (value,suffix='') => Number.isFinite(value)?`${value.toFixed(1)}${suffix}`:'未提供';
const gib = value => number(Number.isFinite(value)?value/1024**3:null,' GiB');
const statuses = {ready:'就绪',legacy:'现有维护工作区',starting:'正在启动',queued:'等待资源',not_started:'尚未启动',stopping:'正在休眠',idle:'已休眠',failed:'运行失败',running:'运行中',succeeded:'已完成',stopped:'已停止',completed:'已完成',error:'失败',round_complete:'本轮完成',limit:'达到运行上限',verified:'已通过',unverified:'未通过验收',model_done:'模型声明完成',blocked:'执行受阻',repair_paused:'等待处理',cancelled:'已取消'};
async function api(path, options={}) {
  const readOnly=['GET','HEAD'].includes((options.method||'GET').toUpperCase());
  if(readOnly&&!options.signal)options={...options,signal:AbortSignal.timeout(15000)};
  const response=await fetch(path,{credentials:'same-origin',cache:'no-store',...options,headers:{...(options.body?{'Content-Type':'application/json'}:{}),...options.headers}});
  const data=await response.json().catch(error=>{if(error?.name==='TimeoutError'||error?.name==='AbortError')throw error;return {};});
  if(response.status===401){window.location.assign('/login');throw new Error('登录已失效。');}
  if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:`请求失败（HTTP ${response.status}）`);
  return data;
}
function clearPageMessage(){
  message.textContent='';
  delete message.dataset.status;
  message.setAttribute('role','status');
}
function showError(error){
  message.dataset.status='error';
  message.setAttribute('role','alert');
  message.textContent=error?.name==='TimeoutError'?'读取超过 15 秒，请重试确认；不会重复提交操作。':error.message;
  if(page==='account'&&error?.name==='TimeoutError'){
    if($('#workspace-title').textContent==='正在读取工作区'){
      $('#workspace-title').textContent='工作区状态未确认';$('#workspace-status').textContent='待确认';
      $('#records').replaceChildren(node('li','记录尚未读取','meta'));
    }
    const retry=node('button','重新读取');retry.type='button';
    retry.addEventListener('click',()=>{retry.disabled=true;void refresh();});message.append(retry);
  }
}
const presence=createPresenceTab({onChange:()=>heartbeat()});
async function heartbeat(){if(document.hidden)return;try{await api('/api/presence',{method:'POST',body:JSON.stringify({tab:presence.id,page})});}catch{}}
$('#logout').addEventListener('click',async event=>{
  const button=event.currentTarget;if(button.disabled)return;button.disabled=true;
  try{await api('/login/logout',{method:'POST',body:'{}'});window.location.assign('/login');}
  catch(error){showError(error);button.disabled=false;}
});
async function session(options){
  const data=await api('/api/session',options);
  $('#maintenance-link').hidden=data.role!=='maintenance';
  for(const link of document.querySelectorAll('.portal-header nav a'))if(link.getAttribute('href')===`/${page}`)link.setAttribute('aria-current','page');
  return data;
}
function renderRecords(data){
  const list=$('#records');list.replaceChildren();
  const records=Array.isArray(data)?data:data.runs||[];
  if(!records.length){
    const empty=node('li',undefined,'records-empty');
    empty.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h4"/></svg>';
    empty.append(node('strong','暂无使用记录'),node('p','完成实验后在这里查看记录'));list.append(empty);return;
  }
  for(const record of records.slice(0,12)){
    const row=node('li'),heading=node('div',undefined,'record-title'),link=node('a',recordDisplayName(record));
    const runId=typeof record.run_id==='string'&&record.run_id?record.run_id:typeof record.id==='string'&&record.id?record.id:'';
    link.href=runId?`/#/logs/run/${encodeURIComponent(runId)}/overview`:'/#logs';heading.append(link,node('span',statuses[record.status]||record.status||'未记录','meta'));
    row.append(heading);
    const task=record.instruction||record.task?.instruction||record.task_description;
    if(typeof task==='string'&&task)row.append(node('p',task,'record-task'));
    row.append(node('p',date(record.started_at||record.created_at||record.start_time),'meta'));
    list.append(row);
  }
}
let accountStartupCheck=0, accountWorkspaceMessage=null, accountReattachPending=false, accountReconnectChecking=false;
const accountStartupPending=workspace=>['starting','queued'].includes(workspace?.status);
function renderAccountWorkspace(workspace,clearMessage=true){
  accountReattachPending=workspace?.reattach_pending===true;
  $('#workspace-status').dataset.status=workspace?.status||'unknown';
  $('#workspace-status').textContent=statuses[workspace?.status]||workspace?.status||'未记录';
  $('#workspace-retry').hidden=workspace?.status!=='failed';
  if(workspace?.error){
    showError(new Error(workspace.error));accountWorkspaceMessage=message.textContent;
  }else if(clearMessage||message.textContent===accountWorkspaceMessage){
    clearPageMessage();accountWorkspaceMessage=null;
  }
}
async function accountRecords(check){
  try{const data=await api('/api/runs?limit=12');if(check===accountStartupCheck)renderRecords(data);}
  catch(error){if(check===accountStartupCheck)$('#records').replaceChildren(node('li',error.message,'meta'));}
}
async function followAccountStartup(workspace){
  const check=++accountStartupCheck;
  if(!accountStartupPending(workspace))return;
  // The gateway may take 660s to boot. Observe only this transition, with a
  // 12-minute bound; queue expiry here never means the workspace itself failed.
  const deadline=Date.now()+720000;
  try{
    for(let attempt=0;attempt<144&&accountStartupPending(workspace);attempt++){
      await new Promise(resolve=>setTimeout(resolve,5000));
      if(check!==accountStartupCheck)return;
      const remaining=deadline-Date.now();if(remaining<=0)break;
      const signal=AbortSignal.timeout(Math.min(10000,remaining));
      const data=await session({signal});
      if(check!==accountStartupCheck)return;
      signal.throwIfAborted();
      if(typeof data.workspace?.status!=='string'||!data.workspace.status)throw new Error('服务器未返回工作区状态');
      workspace=data.workspace;renderAccountWorkspace(workspace,false);
    }
    if(check!==accountStartupCheck)return;
    if(accountStartupPending(workspace)){
      showError(new Error('工作区状态尚未确认：已达到12分钟自动确认上限。请刷新页面查看最新状态。'));
    }else if(workspace?.status==='ready')await accountRecords(check);
  }catch(error){
    if(check===accountStartupCheck)showError(new Error('工作区状态确认失败：'+error.message+'。请刷新页面重新确认。'));
  }
}
async function checkAccountReconnect(){
  if(!accountReattachPending||accountReconnectChecking||document.hidden)return;
  const check=accountStartupCheck;
  if($('#workspace-retry').disabled)return;
  accountReconnectChecking=true;
  try{
    const {workspace}=await session();
    if(check!==accountStartupCheck||$('#workspace-retry').disabled||!workspace?.status)return;
    renderAccountWorkspace(workspace,false);
    if(workspace.status==='ready')await accountRecords(++accountStartupCheck);
    else if(accountStartupPending(workspace))void followAccountStartup(workspace);
  }catch{
    // Keep the last confirmed status and retry this read on the next tick.
  }finally{accountReconnectChecking=false;}
}
async function account(){
  const check=++accountStartupCheck;
  const data=await session();
  if(check!==accountStartupCheck)return;
  $('#workspace-title').textContent=data.name;
  $('#workspace-name-editor').hidden=data.role==='maintenance';
  $('#workspace-name').value=data.name;$('#account-role').textContent=data.role==='maintenance'?'维护人员':'游客';
  $('#access-expiry').textContent=date(data.expires_at);
  if(data.role==='maintenance'){
    $('#workspace-name').readOnly=true;$('#workspace-name-form button').hidden=true;$('#recovery-note').textContent='现有共享工作区与历史记录保留。';
  }
  renderAccountWorkspace(data.workspace);
  await accountRecords(check);
  let workspace=data.workspace;
  if(check===accountStartupCheck&&['not_started','idle'].includes(workspace?.status)){
    try{
      const latest=await session();if(check!==accountStartupCheck)return;
      workspace=latest.workspace;
      if(typeof workspace?.status!=='string'||!workspace.status)throw new Error('服务器未返回工作区状态');
      renderAccountWorkspace(workspace,false);
    }catch(error){if(check===accountStartupCheck)showError(new Error('工作区状态确认失败：'+error.message));return;}
  }
  if(check===accountStartupCheck)void followAccountStartup(workspace);
}
function metric(title,value){const item=node('div'),label=node('dt',title);label.title=title;item.append(label,node('dd',value));return item;}
function capacityMetric(title,used,total){
  const item=metric(title,used);
  item.querySelector('dd').append(node('span',`总容量 ${total}`,'metric-detail'));
  return item;
}
function utilization(item,value){
  // Unknown/out-of-range samples get no bar; the original numeric text remains.
  if(!Number.isFinite(value)||value<0||value>100)return;
  const bar=node('meter');bar.min=0;bar.max=100;bar.value=value;
  bar.className='utilization';bar.setAttribute('aria-hidden','true');bar.title=`${value.toFixed(1)}%`;item.append(bar);
}
function renderMaintenance(data){
  $('#sample-time').textContent=data.sampled_at?`采样于 ${date(data.sampled_at)}${data.age_s>30?'，数据已过期':''}`:'尚未取得采样';
  const services=$('#services');services.replaceChildren();
  const names={frontend:'前端',backend:'维护后端',gateway:'入口网关',workspaces:'工作区网关',runtime:'隔离运行服务',libero_agent:'LIBERO 评测工作进程',lab_error_monitor:'实验异常监控'};
  const counts={ok:0,error:0,waiting:0};
  for(const [name,title] of Object.entries(names)){
    const value=data.services?.[name]||{},item=node('tr',undefined,'service-item');
    item.dataset.status=value.state==='active'&&value.http_ok?'ok':value.state==='unknown'||value.http_ok===undefined?'waiting':'error';
    counts[item.dataset.status]++;
    const state=node('td'),status=node('span',undefined,'service-value');
    status.append(node('i',undefined,'status-dot'),node('span',value.state==='active'?(value.http_ok?'运行正常':value.http_ok===undefined?'连接待确认':'服务暂不可用'):value.state==='inactive'?'未运行':'状态未知'));
    state.append(status);
    const titleCell=node('th',title);titleCell.scope='row';
    item.append(titleCell,state,node('td',number(value.latency_ms,' ms'),'numeric'),node('td',value.http_ok===true?'已连接':value.http_ok===false?'连接失败':'待确认'));
    services.append(item);
    if(value.error){const error=node('tr',undefined,'service-error'),cell=node('td',value.error);cell.colSpan=4;error.append(cell);services.append(error);}
  }
  const health=$('#service-health'),total=Object.keys(names).length;
  health.dataset.status=counts.error?'error':counts.waiting?'waiting':'ok';
  health.textContent=counts.ok===total?`${total} 项服务正常`:[`${counts.ok}/${total} 正常`,counts.error?`${counts.error} 异常`:'',counts.waiting?`${counts.waiting} 待确认`:''].filter(Boolean).join('，');
  const resources=$('#resources'),cpu=metric('CPU使用率',number(data.cpu?.percent,'%')),memory=capacityMetric('已用内存',gib(data.memory?.used_bytes),gib(data.memory?.total_bytes));
  utilization(cpu,data.cpu?.percent);
  if(Number.isFinite(data.memory?.used_bytes)&&data.memory?.total_bytes>0)utilization(memory,100*data.memory.used_bytes/data.memory.total_bytes);
  resources.replaceChildren(cpu,memory);
  const devices=data.gpu?.devices||[];
  if(!devices.length)resources.append(metric('GPU',data.gpu?.status==='unknown'?'状态未知':'未提供'));
  for(const gpu of devices){
    const item=metric(gpu.name||'GPU',number(gpu.percent,'%')),value=item.querySelector('dd');item.className='gpu-metric';
    if(Number.isFinite(gpu.used_mib))value.append(node('span',`显存 ${number(gpu.used_mib/1024,' GiB')} / ${number(gpu.total_mib/1024,' GiB')}`,'metric-detail'));
    if(Number.isFinite(gpu.temperature_c))value.append(node('span',`温度 ${number(gpu.temperature_c,' °C')}`,'metric-detail'));
    utilization(item,gpu.percent);
    resources.append(item);
  }
  resources.append(metric('磁盘可用',gib(data.disk?.free_bytes)));
  const presence=data.presence||{};$('#activity-window').textContent=`最近${presence.window_s||90}秒`;
  $('#activity-counts').replaceChildren(metric('访客身份',String(presence.visitors??0)),metric('维护身份',String(presence.maintenance_identities??0)),metric('标签页',String(presence.tabs??0)),metric('活动连接',String(presence.connections??0)));
  const runtime=data.isolation?.runtime;
  $('#capacity').textContent=runtime?.available?`运行容量 ${runtime.capacity} 个工作区；空闲 ${Math.round((data.isolation?.idle_timeout_s||1800)/60)} 分钟且已暂停、无活动任务或录制时休眠，记录与配置保留。`:(runtime?.error||'隔离运行服务尚未取得状态。');
  const rows=$('#workspaces');rows.replaceChildren();
  const active=new Map((presence.workspaces||[]).map(w=>[w.id,w]));
  const known=new Map((data.isolation?.workspaces||[]).map(w=>[w.id,w]));
  for(const id of active.keys())if(!known.has(id))known.set(id,{id,status:id==='legacy'?'legacy':'not_started'});
  for(const [id,workspace] of known){
    const row=node('tr'),key=node('td',id==='legacy'?'维护工作区':id.slice(0,12),'workspace-key');key.title=id;
    const activity=active.get(id)||{};
    const operation=data.loads?.find(x=>x.workspace===id)?.operation||workspace.load_operation;
    const detail=workspace.error||operation?.error||(operation?`${operation.label} ${Math.floor(operation.elapsed_s||0)}s`:'—');
    const pageNames={workspace:'工作台',rsi:'智能体工作流',routing:'路由决策',comparison:'方法对比',logs:'结果分析',benchmarks:'官方基准',lab:'训练与评测',skills:'技能库','model-api':'模型 API',manual:'使用手册',account:'个人中心',maintenance:'维护监控',login:'登录'};
    row.append(key,node('td',statuses[workspace.status]||workspace.status||'未知'),node('td',(activity.pages||[]).map(value=>pageNames[value]||value).join(' / ')||'—'),node('td',String(activity.tabs||0)),node('td',String(activity.connections||0)),node('td',detail));rows.append(row);
  }
  if(!known.size){const row=node('tr'),cell=node('td','暂无活跃工作区');cell.colSpan=6;row.append(cell);rows.append(row);}
  renderLabErrors(data.lab_errors);
}
const labErrorCategories={wall_clock_budget:'单任务超时',model_gateway:'模型网关异常',harness_session:'Harness 会话异常',provider_chat_conversion:'协议转换异常',resource_admission:'资源调度异常',blocked_environment:'环境条件不足',mcp_contract:'MCP 工具契约',backend_restart:'后端重启中断',user_stop:'手动停止',unclassified:'未分类异常'};
function renderLabErrors(labErrors){
  const section=$('#lab-errors-section');
  if(!section)return;
  if(!labErrors||typeof labErrors!=='object'||labErrors.available===false){section.hidden=true;return;}
  section.hidden=false;
  const summary=labErrors.summary&&typeof labErrors.summary==='object'?labErrors.summary:labErrors;
  const generated=summary.generated_at||labErrors.updated_at;
  const meta=$('#lab-errors-meta');
  if(meta)meta.textContent=generated?`更新于 ${date(generated)}`:'实时监控';
  const grid=$('#lab-errors-summary');
  if(grid){
    const items=[];
    const recorded=summary.recorded_events??labErrors.recorded_events;
    if(Number.isFinite(recorded))items.push(metric('记录事件',String(recorded)));
    if(Number.isFinite(summary.jobs))items.push(metric('扫描作业',String(summary.jobs)));
    if(Number.isFinite(summary.workspaces))items.push(metric('涉及工作区',String(summary.workspaces)));
    const byCategory=summary.by_category&&typeof summary.by_category==='object'?Object.entries(summary.by_category).filter(([,n])=>Number.isFinite(n)&&n>0).sort((a,b)=>b[1]-a[1]):[];
    for(const [cat,count] of byCategory.slice(0,5))items.push(metric(labErrorCategories[cat]||cat,String(count)));
    grid.replaceChildren(...items);
  }
  const tbody=$('#lab-errors-recent');
  if(tbody){
    tbody.replaceChildren();
    const recent=Array.isArray(labErrors.recent)?labErrors.recent:Array.isArray(summary.latest)?summary.latest:Array.isArray(labErrors.latest)?labErrors.latest:[];
    if(!recent.length){
      const row=node('tr'),cell=node('td','暂无近期测评故障记录');cell.colSpan=4;row.append(cell);tbody.append(row);
    }else{
      for(const item of [...recent].reverse().slice(0,20)){
        const row=node('tr');
        const ws=typeof item.workspace_id==='string'?item.workspace_id.slice(0,12):'—';
        const task=item.task_name||item.task_id||item.job_id||'—';
        const errText=typeof item.error==='string'&&item.error.trim()?item.error.trim().slice(0,220):(item.analysis||item.status||'—');
        const cat=labErrorCategories[item.category]||item.category||'未分类';
        const wsCell=node('td',`${ws} / ${task}`);if(item.workspace_id)wsCell.title=item.workspace_id;
        row.append(node('td',date(item.recorded_at)),node('td',cat),wsCell,node('td',errText));
        tbody.append(row);
      }
    }
  }
}
let refreshing=false;
async function refresh(){
  if(refreshing)return;refreshing=true;
  const button=$('#refresh-metrics');if(button)button.disabled=true;
  try{
    if(page==='maintenance'){const data=await api('/api/maintenance');clearPageMessage();renderMaintenance(data);}
    else await account();
  }
  catch(error){showError(error);}
  finally{refreshing=false;if(button)button.disabled=false;}
}
if(page==='account'){
  $('#workspace-name-form').addEventListener('submit',async event=>{
    event.preventDefault();const button=event.currentTarget.querySelector('button');if(button.disabled)return;button.disabled=true;
    try{const saved=await api('/api/session/name',{method:'POST',body:JSON.stringify({name:$('#workspace-name').value.trim()})});$('#workspace-title').textContent=saved.name;$('#workspace-name').value=saved.name;message.setAttribute('role','status');message.dataset.status='success';message.textContent='名称已保存。';}
    catch(error){showError(error);}finally{button.disabled=false;}
  });
  $('#workspace-retry').addEventListener('click',async event=>{
    const button=event.currentTarget;if(button.disabled)return;button.disabled=true;
    try{await api('/api/session/retry',{method:'POST',body:'{}'});await account();}
    catch(error){showError(error);}finally{button.disabled=false;}
  });
}else $('#refresh-metrics').addEventListener('click',refresh);
session().then(refresh).catch(showError);
let heartbeatTimer=null,maintenanceTimer=null,reconnectTimer=null;
function stopTimers(){
  if(heartbeatTimer!==null){clearInterval(heartbeatTimer);heartbeatTimer=null;}
  if(maintenanceTimer!==null){clearInterval(maintenanceTimer);maintenanceTimer=null;}
  if(reconnectTimer!==null){clearInterval(reconnectTimer);reconnectTimer=null;}
}
function syncTimers(){
  if(document.hidden){stopTimers();return;}
  void heartbeat();
  if(heartbeatTimer===null)heartbeatTimer=setInterval(heartbeat,30000);
  if(page==='maintenance'&&maintenanceTimer===null)maintenanceTimer=setInterval(refresh,10000);
  if(page==='account'&&reconnectTimer===null)reconnectTimer=setInterval(checkAccountReconnect,5000);
}
document.addEventListener?.('visibilitychange',()=>{syncTimers();if(!document.hidden&&page==='maintenance')void refresh();});
window.addEventListener?.('pagehide',stopTimers);
window.addEventListener?.('pageshow',syncTimers);
syncTimers();
