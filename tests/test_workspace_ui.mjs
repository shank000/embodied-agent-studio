// DOM/contract checks only. Real screenshot/click review belongs to the desktop.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {parseHTML} from 'linkedom';
import postcss from 'postcss';

test('loading shows real stages, full errors, elapsed time and one explicit retry',async()=>{
  const {document,window}=parseHTML('<main><section id="tieract-context"></section><aside id="studio-library"></aside></main>');
  const listeners={},calls=[];let now=100000;
  const context=vm.createContext({document,window:{addEventListener:(name,handler)=>listeners[name]=handler},setInterval(){},Date:{now:()=>now}});
  vm.runInContext(fs.readFileSync(new URL('../src/loading_progress.js',import.meta.url),'utf8').replace(/\bexport /g,''),context);
  context.request=async(...args)=>calls.push(args);context.state={backend:{engine_id:'robodojo'},backend_switching:false};
  vm.runInContext('initLoadingProgress({request,getState:()=>state})',context);
  context.snapshot={load_operation:{id:'native-1',action:'scene',target:{scene_id:'pour_liquid',seed:1},started_at:90,elapsed_s:10,status:'running',stage:'scene',history:[{stage:'runtime'},{stage:'scene'}]}};
  vm.runInContext('renderLoadingProgress(snapshot)',context);
  assert.equal(document.querySelector('.loading-label').textContent,'加载机器人与场景');
  assert.match(document.querySelector('time').textContent,/10 秒/);
  assert.deepEqual([...document.querySelectorAll('li')].map(n=>n.textContent),['启动运行时','加载机器人与场景']);
  assert.doesNotMatch(document.querySelector('#loading-progress').textContent,/%/);
  const reason='<native error>\nUnStableError / physical evidence';
  context.snapshot.load_operation={...context.snapshot.load_operation,status:'failed',error:reason,stage:'failed'};
  vm.runInContext('renderLoadingProgress(snapshot)',context);
  assert.equal(document.querySelector('.loading-error').textContent,reason);
  assert.equal(document.querySelector('native'),null);
  document.querySelector('.loading-retry').click();await Promise.resolve();
  assert.equal(calls.length,1);assert.equal(calls[0][0],'/api/command');assert.equal(calls[0][1].seed,1);
  const progress=document.querySelector('#loading-progress');
  context.snapshot.load_operation={...context.snapshot.load_operation,status:'succeeded',stage:'succeeded',error:null,elapsed_s:127};
  vm.runInContext('renderLoadingProgress(snapshot)',context);
  assert.equal(progress.parentElement.id,'studio-library','completed details do not occupy the main summary');
  assert.match(progress.textContent,/127 秒/);assert.equal(progress.querySelector('ol').hidden,false,'reported stages remain accessible');
  context.snapshot.load_operation={...context.snapshot.load_operation,status:'running',stage:'scene',elapsed_s:0};
  vm.runInContext('renderLoadingProgress(snapshot)',context);
  assert.equal(progress.parentElement.id,'tieract-context');assert.equal(document.querySelectorAll('#loading-progress').length,1);assert.equal(calls.length,1,'presentation does not resubmit a load');
});

function resourceProgressFixture(cancelWait){
  const {document}=parseHTML('<main><section id="tieract-context"></section><aside id="studio-library"></aside><img id="old-frame" src="/api/frame.jpg"></main>');
  const listeners={},intervals=[];
  const scope=vm.createContext({document,window:{addEventListener:(name,handler)=>listeners[name]=handler},setInterval:fn=>intervals.push(fn),Date:{now:()=>100000}});
  vm.runInContext(fs.readFileSync(new URL('../src/loading_progress.js',import.meta.url),'utf8').replace(/\bexport /g,''),scope);
  scope.cancelWait=cancelWait;scope.request=()=>{throw new Error('No load or mutation expected');};
  scope.state={ready:true,backend_switching:false,load_operation:null,resource_wait:{status:'waiting',request_id:'queue-001',elapsed_s:123,target:{engine_id:'omnigibson'},reason:'原生额度已使用',position:2}};
  vm.runInContext('initLoadingProgress({request,cancelWait,getState:()=>state});renderLoadingProgress(state)',scope);
  return {document,scope,listeners,render:()=>vm.runInContext('renderLoadingProgress(state)',scope)};
}

test('refresh restores native queue with reason, elapsed and cancel while retaining the old frame',()=>{
  const f=resourceProgressFixture(async()=>{}),q=selector=>f.document.querySelector(selector);
  assert.equal(q('.loading-label').textContent,'等待仿真资源');
  assert.match(q('.loading-reason').textContent,/原生额度已使用.*队列位置 2/);
  assert.equal(q('time').textContent,'已用 123 秒');assert.equal(q('.loading-cancel').hidden,false);
  assert.equal(q('.loading-cancel').disabled,false);assert.equal(q('.loading-retry').hidden,true);
  assert.equal(q('#loading-progress').getAttribute('aria-busy'),'true');
  assert.equal(q('#old-frame').getAttribute('src'),'/api/frame.jpg');assert.doesNotMatch(q('#loading-progress').textContent,/%/);
  f.scope.state.resource_wait.cancel_requested=true;f.render();
  assert.equal(q('.loading-cancel').disabled,true);assert.match(q('.loading-reason').textContent,/已请求取消/);
  assert.equal(q('.loading-label').textContent,'等待仿真资源','accepted cancellation is not yet complete');
});

test('storage full is a terminal error and is not shown with a wait timer',()=>{
  const f=resourceProgressFixture(()=>{throw new Error('No wait cancellation after storage full');});
  f.scope.state={ready:false,error:'工作区存储容量已满，已有记录保留。',workspace:{status:'failed',error:'工作区存储容量已满，已有记录保留。',queue:{status:'waiting',elapsed_s:97,position:1,reason:'工作区存储容量已满，已有记录保留。'}},load_operation:null};f.render();
  assert.equal(f.document.querySelector('.loading-label').textContent,'加载失败');
  assert.equal(f.document.querySelector('.loading-error').textContent,'工作区存储容量已满，已有记录保留。');
  assert.equal(f.document.querySelector('.loading-error').hidden,false);
  assert.doesNotMatch(f.document.querySelector('.loading-label').textContent,/等待工作区资源/);
  assert.doesNotMatch(f.document.body.textContent,/等待工作区资源/);
  const elapsed=f.document.querySelector('.loading-elapsed').textContent;
  assert.doesNotMatch(elapsed,/97/);
  assert.equal(f.document.querySelector('.loading-cancel').hidden,true);
  assert.equal(f.document.querySelector('.loading-meter').hidden,true);
});

test('initial workspace queue is separate and cannot send native cancellation',()=>{
  const f=resourceProgressFixture(()=>{throw new Error('No native cancellation for workspace queue');});
  f.scope.state={ready:false,workspace:{queue:{status:'waiting',elapsed_s:7,position:1,reason:'等待空闲工作区资源。'}},load_operation:null};f.render();
  assert.equal(f.document.querySelector('.loading-label').textContent,'等待工作区资源');
  assert.equal(f.document.querySelector('.loading-cancel').hidden,true);
  f.document.querySelector('.loading-cancel').click();
  f.scope.state={ready:true};f.render();assert.equal(f.document.querySelector('#loading-progress').hidden,true);
});

test('cancel button submits once and exposes terminal cancellation with full cause',async()=>{
  let settle,callbacks;const calls=[];
  const f=resourceProgressFixture((id,options)=>{calls.push(id);callbacks=options;return new Promise(resolve=>settle=resolve);});
  const button=f.document.querySelector('.loading-cancel');button.click();button.click();
  assert.equal(calls.length,1);assert.equal(calls[0],'queue-001');assert.equal(button.disabled,true);
  callbacks.onPending('已请求取消，正在核对结果。');
  assert.equal(f.document.querySelector('.loading-label').textContent,'等待仿真资源');
  const operation={id:'queue-001',action:'backend_select',status:'failed',cancelled:true,error:'<original cancellation>\nSDK not started',target:{engine_id:'omnigibson'}};
  settle({cancelled:true,operation});await new Promise(resolve=>setImmediate(resolve));
  assert.equal(f.document.querySelector('.loading-label').textContent,'已取消等待');
  assert.equal(f.document.querySelector('.loading-error').textContent,operation.error);
  assert.equal(f.document.querySelector('original'),null);assert.equal(button.hidden,true);
  assert.equal(f.document.querySelector('.loading-retry').hidden,false);
});

test('uncertain cancellation keeps its error available and never enables a repeat POST',async()=>{
  const f=resourceProgressFixture(async()=>{const error=new Error('network original');error.unconfirmed=true;throw error;});
  f.document.querySelector('.loading-cancel').click();await new Promise(resolve=>setImmediate(resolve));
  assert.match(f.document.querySelector('.loading-error').textContent,/network original/);
  f.render();assert.equal(f.document.querySelector('.loading-cancel').disabled,true);
  assert.equal(f.document.querySelector('.loading-label').textContent,'等待仿真资源');
});

test('launch-winning cancellation preserves the running phase and hides cancellation',async()=>{
  const f=resourceProgressFixture(async()=>({cancelled:false,launch_won:true,operation:{id:'queue-001',status:'running',stage:'runtime',elapsed_s:0}}));
  f.document.querySelector('.loading-cancel').click();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(f.document.querySelector('.loading-label').textContent,'启动运行时');
  assert.equal(f.document.querySelector('.loading-cancel').hidden,true);
  assert.equal(f.document.querySelector('.loading-retry').hidden,true);
});

test('maintenance service columns and per-device metrics preserve real values and unknowns',()=>{
  const {document}=parseHTML(fs.readFileSync(new URL('../web/portal/maintenance.html',import.meta.url),'utf8'));
  const source=fs.readFileSync(new URL('../web/portal/portal.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'');
  const context=vm.createContext({document,createPresenceTab:()=>({id:'test-tab'}),window:{location:{assign(){}}},fetch:async()=>({ok:true,json:async()=>({})}),setInterval(){}});
  vm.runInContext(source.slice(0,source.indexOf('session().then')),context);
  context.sample={cpu:{percent:0},memory:{used_bytes:47.5*1024**3,total_bytes:128*1024**3},disk:{free_bytes:950*1024**3},gpu:{devices:[{name:'NVIDIA GB10',percent:34.5,used_mib:6400,total_mib:131072,temperature_c:52}]},services:{frontend:{state:'active',http_ok:true,latency_ms:0,http_status:200},backend:{state:'active',http_ok:false,latency_ms:125000,http_status:503,error:'<original error>\nHTTP body retained'}},presence:{},isolation:{}};
  const before=JSON.stringify(context.sample);vm.runInContext('renderMaintenance(sample)',context);
  assert.deepEqual([...document.querySelectorAll('.service-table thead th')].map(n=>n.textContent),['名称','状态','延迟','连接']);
  const services=[...document.querySelectorAll('#services .service-item')];assert.equal(services.length,7);
  assert.deepEqual([...services[0].children].map(n=>n.textContent),['前端','运行正常','0.0 ms','已连接']);
  assert.deepEqual([...services[1].children].map(n=>n.textContent),['维护后端','服务暂不可用','125000.0 ms','连接失败']);
  assert.equal(document.querySelector('.service-error td').textContent,context.sample.services.backend.error);assert.equal(document.querySelector('#services original'),null);
  const memory=[...document.querySelectorAll('#resources>div')].find(n=>n.querySelector('dt').textContent==='已用内存');
  assert.equal(memory.querySelector('dd').firstChild.textContent,'47.5 GiB');assert.equal(memory.querySelector('.metric-detail').textContent,'总容量 128.0 GiB');
  const gpu=document.querySelector('.gpu-metric');assert.equal(gpu.querySelector('dd').firstChild.textContent,'34.5%');assert.match(gpu.textContent,/显存 6.3 GiB \/ 128.0 GiB/);assert.match(gpu.textContent,/温度 52.0 °C/);
  assert.equal(document.querySelectorAll('#resources>div').length,4,'temperature is part of its device rather than an unrelated fifth column');assert.equal(JSON.stringify(context.sample),before);
  assert.equal(document.querySelector('#service-health').textContent,'1/7 正常，1 异常，5 待确认');
  assert.equal(document.querySelector('#service-health').dataset.status,'error');
  assert.equal(memory.querySelector('meter').value,47.5/128*100);
  assert.equal(gpu.querySelector('meter').value,34.5);
  assert.equal(document.querySelector('#resources>div meter').value,0,'zero load is real data');

  context.sample.memory={used_bytes:null};context.sample.gpu={status:'unknown'};vm.runInContext('renderMaintenance(sample)',context);
  assert.match(document.querySelector('#resources').textContent,/已用内存未提供总容量 未提供/);assert.match(document.querySelector('#resources').textContent,/GPU状态未知/);
  assert.equal(document.querySelectorAll('#resources meter').length,1,'unknown memory/GPU and disk without utilization have no invented bar');
});

test('a pending client load rejects a second mutation; physical action gets no retry ID',async()=>{
  let release;const calls=[];const pending=new Promise(resolve=>release=resolve);
  const context=vm.createContext({Date,crypto:{randomUUID:()=> 'test-load-id-001'},fetch:async(url,options)=>{calls.push({url,...options});await pending;return {ok:true,status:200,json:async()=>({ok:true})};}});
  vm.runInContext(fs.readFileSync(new URL('../src/simulation_request.js',import.meta.url),'utf8').replace(/^import .*;\s*$/gm,'').replace(/\bexport /g,''),context);
  const first=context.simulationRequest('/api/command',{action:'scene',scene_id:'tabletop'});
  await assert.rejects(context.simulationRequest('/api/simulators/select',{engine_id:'mujoco'}),/已有加载/);
  assert.equal(calls.length,1);assert.equal(calls[0].headers['Idempotency-Key'],'test-load-id-001');
  release();await first;await context.simulationRequest('/api/command',{action:'control',index:0,value:0.01});
  assert.equal(calls[1].headers['Idempotency-Key'],undefined);
});

test('a sleeping workspace rejects a task once without polling or repeating the POST',async()=>{
  const calls=[];
  const context=vm.createContext({Date,crypto:{randomUUID:()=> 'sleeping-load-001'},fetch:async(...args)=>{
    calls.push(args);return {ok:false,status:503,json:async()=>({detail:'工作区正在休眠，本次请求未执行；请等待完成后重新操作。',executed:false})};
  }});
  vm.runInContext(fs.readFileSync(new URL('../src/simulation_request.js',import.meta.url),'utf8').replace(/^import .*;\s*$/gm,'').replace(/\bexport /g,''),context);
  await assert.rejects(context.simulationRequest('/api/simulators/select',{engine_id:'mujoco'}),/本次请求未执行/);
  assert.equal(calls.length,1);assert.equal(calls[0][1].method,'POST');
});

test('maintenance distinguishes unknown resources, identities, tabs and connections without HTML injection',()=>{
  const {document}=parseHTML(fs.readFileSync(new URL('../web/portal/maintenance.html',import.meta.url),'utf8'));
  const source=fs.readFileSync(new URL('../web/portal/portal.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'');
  const context=vm.createContext({document,createPresenceTab:()=>({id:'test-tab'}),crypto:{randomUUID:()=> 'test-tab'},window:{location:{assign(){}}},fetch:async()=>({ok:true,json:async()=>({})}),setInterval(){}});
  vm.runInContext(source.slice(0,source.indexOf('session().then')),context);
  context.sample={cpu:{percent:null},gpu:{status:'unknown'},services:{backend:{state:'active',http_ok:false}},presence:{visitors:1,tabs:2,connections:4,window_s:90,workspaces:[{id:'a'.repeat(32),pages:['logs'],tabs:2,connections:4}]},isolation:{runtime:{available:true,capacity:2},idle_timeout_s:1800,workspaces:[{id:'a'.repeat(32),status:'failed',error:'<img onerror="unsafe"> original failure'}]}};
  vm.runInContext('renderMaintenance(sample)',context);
  assert.match(document.querySelector('#resources').textContent,/未提供/);
  assert.match(document.querySelector('#activity-counts').textContent,/访客身份1/);
  assert.match(document.querySelector('#activity-counts').textContent,/标签页2/);
  assert.match(document.querySelector('#activity-counts').textContent,/活动连接4/);
  assert.match(document.querySelector('#workspaces').textContent,/original failure/);
  assert.equal(document.querySelector('#workspaces img'),null);
  assert.equal(document.querySelector('#services .service-item:nth-child(2)').dataset.status,'error');
  assert.match(document.querySelector('#capacity').textContent,/空闲 30 分钟且已暂停、无活动任务或录制时休眠/);
  context.sample.isolation.workspaces[0]={id:'a'.repeat(32),status:'stopping'};
  vm.runInContext('renderMaintenance(sample)',context);
  assert.match(document.querySelector('#workspaces').textContent,/正在休眠/);
});

test('portal retains accessible headings; product typography stays scoped to the workbench',()=>{
  for(const page of ['account','maintenance']){
    const {document}=parseHTML(fs.readFileSync(new URL(`../web/portal/${page}.html`,import.meta.url),'utf8'));
    assert.equal(document.querySelectorAll('h1').length,1);
    assert.ok(document.querySelector('nav[aria-label]'));
    assert.equal(document.querySelector('#page-message').getAttribute('aria-live'),'polite');
    for(const button of document.querySelectorAll('button'))assert.ok(button.textContent.trim());
  }
  const values=new Map();postcss.parse(fs.readFileSync(new URL('../src/radix.css',import.meta.url),'utf8')).walkDecls(d=>values.set(d.prop,d.value));
  assert.deepEqual(['--font-meta','--font-body','--font-title'].map(n=>values.get(n)),['14px','16px','28px']);
  const files=fs.readdirSync(new URL('../src/',import.meta.url)).filter(n=>n.endsWith('.css')).map(n=>new URL('../src/'+n,import.meta.url));
  files.push(new URL('../web/portal/portal.css',import.meta.url));
  for(const path of files)assert.doesNotThrow(()=>postcss.parse(fs.readFileSync(path,'utf8')));
  const product=postcss.parse(fs.readFileSync(new URL('../src/product_surface.css',import.meta.url),'utf8'));
  const scoped=product.nodes.find(n=>n.selector==='body.studio-ui[data-studio-page]');
  const tokens=new Map(scoped.nodes.map(n=>[n.prop,n.value]));
  assert.deepEqual(['--font-meta','--font-body','--font-title'].map(n=>tokens.get(n)),['12px','14px','20px']);
});
