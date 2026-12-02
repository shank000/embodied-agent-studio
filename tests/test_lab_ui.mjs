import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {dom} from './dom_fixture.mjs';
import {labJobFor} from '../src/lab_job_state.js';
const cleanPath=p=>String(p||'').split('?')[0];
const isJobListPath=p=>/\/jobs(?:\?|$)/.test(String(p||''));
const source=await readFile(new URL('../src/lab.js',import.meta.url),'utf8');
const evidenceSource=await readFile(new URL('../src/lab_evidence.js',import.meta.url),'utf8');
import './browser_modules.mjs';
const {initLab,initLabDeepLinks,labErrorMessage,labStatus,percentage,parseSeeds,datasetPayload,labRequestError,evaluationProgress,isWallTimeLimit,benchmarkIdentity,benchmarkSeries}=await import('../src/lab.js');
const html=await readFile(new URL('../index.html',import.meta.url),'utf8');
const main=await readFile(new URL('../src/main.js',import.meta.url),'utf8');
const studio=await readFile(new URL('../src/studio.js',import.meta.url),'utf8');
const research=await readFile(new URL('../src/research.js',import.meta.url),'utf8');

test('lab navigation preserves existing IDs and ordinary skill/account routing',()=>{
 const {document}=dom(html);
 for(const id of ['workspace-view','rsi-view','comparison-view','logs-view'])assert.ok(document.getElementById(id),id);
 assert.ok(document.querySelector('[data-page=lab]'));assert.ok(document.querySelector('[data-page=skills]'));
 assert.match(studio,/names\.lab=/);assert.match(studio,/lab:'训练与评测'/);
 assert.match(research,/'manual','lab'/);assert.ok(main.indexOf('initLab({')<main.indexOf('initResearch({'));
});
test('native metrics stay unknown, invalid seeds and empty imported data rejected',()=>{
 assert.equal(percentage(null),'未记录');assert.equal(percentage(1/4),'25.0%');assert.equal(labStatus('not_run'),'未运行');
 assert.equal(labStatus('waiting_resource'),'等待仿真资源');
 assert.equal(labErrorMessage({detail:[{loc:['body','max_sim_time_s'],msg:'Input should be less than or equal to 7200'}]},422),'max_sim_time_s：Input should be less than or equal to 7200');
 assert.equal(labErrorMessage({detail:'当前状态已变化'},409),'当前状态已变化');
 assert.equal(labErrorMessage({},422),'提交内容未通过校验；请展开具体字段后重试。');
 assert.deepEqual(parseSeeds('42,43'),[42,43]);for(const x of ['', '42,42','1,a','4294967296'])assert.throws(()=>parseSeeds(x));
 assert.throws(()=>datasetPayload('{"schema_version":"tieract-selector-data-v1","samples":[]}'));
});
test('wall-clock limits are incomplete, while genuine timeouts remain errors',()=>{
 const attempts=[
  {status:'timed_out',limit_reached:'max_wall_time',error:'单任务墙钟预算已耗尽。'},
  {status:'failed',error:'单任务墙钟预算已耗尽。'},
  {status:'failed',error:'模型服务请求超时'}];
 assert.equal(isWallTimeLimit(attempts[0]),true);assert.equal(isWallTimeLimit(attempts[1]),true);assert.equal(isWallTimeLimit(attempts[2]),false);
 assert.equal(labStatus('timed_out'),'达到时限');
 const progress=evaluationProgress({status:'completed',attempts});
 assert.equal(progress.counts.timed_out,2);assert.equal(progress.counts.failed,1);
 assert.deepEqual(progress.errors.map(item=>item.error),['模型服务请求超时']);
});
test('benchmark series use real task outcomes and preserve missing coverage',()=>{
 assert.equal(benchmarkIdentity({spec:{backend:'robodojo'}}).label,'RoboDojo');
 assert.equal(benchmarkIdentity({spec:{backend:'libero'}}).label,'LIBERO');
 const series=benchmarkSeries({kind:'evaluation',spec:{backend:'robodojo'},
  methods:{m1:{recipe:{name:'方案 A'}}},tasks:[
   {method_id:'m1',successes:1,planned:2,executed:2,valid_evaluations:2},
   {method_id:'m1',successes:0,planned:1,executed:1,valid_evaluations:1}],
  attempts:[{method_id:'m1',status:'timed_out',limit_reached:'max_wall_time'}]});
 assert.equal(series.length,1);assert.equal(series[0].name,'方案 A');assert.equal(series[0].valid,3);
 assert.equal(series[0].successes,1);assert.ok(Math.abs(series[0].rate-1/3)<1e-12);assert.equal(series[0].timedOut,1);
 const missing=benchmarkSeries({kind:'evaluation',spec:{backend:'libero'},aggregate:{planned:2,executed:0,valid_evaluations:0,successes:0}});
 assert.equal(missing[0].rate,null);
});
test('lab mounting and tabs do not run jobs, nav links or alter workspace controllers',()=>{
 const {document,window,Event}=dom('<button data-page="lab"></button><button data-page="benchmarks"></button><section id="lab-view" hidden></section>');
 const before={fetch:globalThis.fetch,document:globalThis.document,window:globalThis.window,setTimeout:globalThis.setTimeout,clearTimeout:globalThis.clearTimeout};
 Object.assign(globalThis,{document,window,setTimeout:()=>1,clearTimeout:()=>{}});const requests=[];
 globalThis.fetch=async(path,options={})=>{
  requests.push([path,options.method||'GET']);
  return {ok:true,json:async()=>({models:[],providers:[]})};
 };
 try{
  const api=initLab();assert.ok(api);assert.deepEqual(requests,[['/api/model-api/catalog','GET']]);
  const tabs=[...document.querySelectorAll('[data-lab-tab]')];
  assert.deepEqual(tabs.map(tab=>tab.dataset.labTab),['bench','training','train','remote','history','references']);
  const remote=tabs.find(tab=>tab.dataset.labTab==='remote');
  remote.dispatchEvent(new Event('click'));assert.equal(remote.getAttribute('aria-selected'),'true');
  assert.equal(document.querySelector('[data-lab-pane=remote]').hidden,false);
  assert.equal(document.querySelector('#lab-remote-start').disabled,true);
  assert.equal(document.querySelector('#lab-evaluate').disabled,true);assert.equal(document.querySelector('#lab-evaluate').getAttribute('aria-disabled'),'true');
  assert.equal(document.querySelector('#lab-adopt').disabled,true);
  assert.ok(document.querySelector('#lab-stop'));
  assert.deepEqual(requests,[['/api/model-api/catalog','GET']]);
 }finally{Object.assign(globalThis,before);}
});
test('bounded form budgets, exact task IDs and static adoption remain explicit',()=>{
 const {document,window}=dom('<section id="lab-view" hidden></section>');const before={document:globalThis.document,window:globalThis.window,setTimeout:globalThis.setTimeout};
 Object.assign(globalThis,{document,window,setTimeout:()=>1});
 try{initLab();const form=document.querySelector('#lab-bench');const steps=form.querySelector('[name=max_steps]');assert.equal(steps.hasAttribute('max'),false);assert.equal(steps.getAttribute('min'),'1');assert.equal(steps.getAttribute('step'),'1');assert.equal(form.querySelector('[name=max_wall_time_s]').value,'3600');assert.equal(document.querySelector('#lab-adopt').textContent,'另存为测评方法');}
 finally{Object.assign(globalThis,before);}
 assert.match(source,/row\.attempts/);assert.match(evidenceSource,/item\.success===true/);assert.match(source,/embodiworks:open-result/);
});


test('lab/manual deep links use the existing navigation click and preserve path/query',()=>{
 const {document,Event}=dom('<button data-page="lab">训练与评测</button><button data-page="skills">技能库</button><button data-page="manual">手册</button><button data-page="workspace">工作台</button>');
 const listeners=new Map(),calls=[];
 const win={location:{hash:'#lab',pathname:'/',search:'?fixture=1'},history:{state:{kept:true},replaceState(state,_,url){calls.push(url);assert.equal(state.kept,true);win.location.hash=url.includes('#')?'#'+url.split('#')[1]:'';}},addEventListener:(k,f)=>listeners.set(k,f),removeEventListener:k=>listeners.delete(k)};
 let selected='';for(const b of document.querySelectorAll('[data-page]'))b.addEventListener('click',()=>selected=b.dataset.page);
 const dispose=initLabDeepLinks({win,doc:document});assert.equal(selected,'lab');assert.equal(calls.at(-1),'/?fixture=1#lab');
 win.location.hash='#manual';listeners.get('hashchange')();assert.equal(selected,'manual');
 win.location.hash='#skills';listeners.get('hashchange')();assert.equal(selected,'skills');
 document.querySelector('[data-page=workspace]').dispatchEvent(new Event('click'));assert.equal(win.location.hash,'');
 win.location.hash='#unknown';listeners.get('hashchange')();assert.equal(selected,'workspace');dispose();assert.equal(listeners.size,0);
 assert.match(main,/Nested page navigation handles both current and legacy deep links/);
});



test('job polling updates the list and detail from the same completed record',async()=>{
 const {document,window,Event}=dom('<section id="lab-view"></section>');
 const before={fetch:globalThis.fetch,document:globalThis.document,window:globalThis.window,setTimeout:globalThis.setTimeout,CustomEvent:globalThis.CustomEvent};let poll;
 const job={id:'job-test',kind:'evaluation',status:'running',created_at:'2026-11-08T00:00:00Z'};
 Object.assign(globalThis,{document,window,CustomEvent:window.CustomEvent,setTimeout:fn=>{if(fn.name==='poll')poll=fn;return 1;}});
 globalThis.fetch=async path=>({ok:true,json:async()=>cleanPath(path).endsWith('/jobs/job-test')?{...job}:isJobListPath(path)?[{...job}]:[]});
 try{
  const lab=initLab();lab.tab('history');await lab.refresh();const row=document.querySelector('[data-job-id="job-test"]');assert.match(row.getAttribute('aria-label'),/运行中 \/ 任务评测/);assert.equal(row.dataset.state,'running');assert.equal(document.querySelector('#lab-stop').textContent,'停止测评');
  row.dispatchEvent(new Event('click'));await new Promise(resolve=>setImmediate(resolve));
  job.status='completed';await poll();
  assert.match(row.getAttribute('aria-label'),/已结束 \/ 任务评测/);assert.equal(row.dataset.state,'completed');assert.equal(document.querySelector('#lab-job-title').textContent,'任务测评');assert.equal(document.querySelector('#lab-job-state').textContent,'已结束');assert.equal(document.querySelector('#lab-stop').hidden,true);
  job.kind='selector_training';job.status='running';row.dispatchEvent(new Event('click'));await new Promise(resolve=>setImmediate(resolve));assert.equal(document.querySelector('#lab-stop').textContent,'停止训练');
  job.status='cancelling';await poll();assert.equal(document.querySelector('#lab-stop').textContent,'正在停止…');assert.equal(document.querySelector('#lab-stop').disabled,true);
 }finally{Object.assign(globalThis,before);}
});

test('job names, separate record groups and batch confirmation keep training records out of evaluation deletion',async()=>{
 let jobs=[
  {id:'job-a',kind:'evaluation',status:'completed',created_at:'2026-11-13T00:00:00Z',
   frozen_plan:{display_name:'叠碗对照'}},
  {id:'job-b',kind:'training',status:'failed',created_at:'2026-11-13T00:01:00Z'},
  {id:'job-active',kind:'evaluation',status:'waiting_resource',created_at:'2026-11-13T00:02:00Z'}],body=null,renamed=null;
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();for(let i=0;i<3;i++)await tick();
  assert.equal(document.querySelector('#lab-history-title').textContent,'测评任务');
  assert.equal(document.querySelectorAll('#lab-jobs .lab-job-row').length,2);
  assert.equal(document.querySelector('[data-job-row=job-b]'),null);
  const old=document.querySelector('[data-job-row=job-a]');
  assert.equal(old.querySelector('.record-job-name').textContent,'叠碗对照');
  old.querySelector('[data-job-rename]').click();
  const dialog=document.querySelector('#lab-job-dialog'),submit=()=>dialog.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true}));
  dialog.querySelector('input').value='碗序对照 · 42';
  submit();for(let i=0;i<3;i++)await tick();
  assert.deepEqual(renamed,{name:'碗序对照 · 42',expected_name:null});
  assert.equal(old.querySelector('.record-job-name').textContent,'碗序对照 · 42');
  const active=document.querySelector('[data-job-select="job-active"]');assert.equal(active.disabled,true);
  const all=document.querySelector('#lab-jobs-all');assert.equal(all.disabled,false);all.click();
  assert.equal(document.querySelectorAll('[data-job-select]:checked').length,1);
  const remove=document.querySelector('#lab-jobs-delete');assert.equal(remove.disabled,false);assert.match(remove.textContent,/删除所选/);
  remove.click();assert.match(dialog.querySelector('h3').textContent,/删除 1 条测评记录/);assert.equal(body,null);
  assert.match(dialog.querySelector('ul').textContent,/碗序对照/);
  submit();for(let i=0;i<4;i++)await tick();
  assert.deepEqual(body.job_ids,['job-a']);
  assert.equal(document.querySelectorAll('#lab-jobs .lab-job-row').length,1);
  assert.match(document.querySelector('#lab-jobs').textContent,/等待仿真资源/);
  assert.match(document.querySelector('#lab-message').textContent,/已删除 1 条记录/);
  document.querySelector('[data-record-kind=training]').click();for(let i=0;i<3;i++)await tick();
  assert.equal(document.querySelector('#lab-history-title').textContent,'训练任务');
  assert.equal(document.querySelectorAll('#lab-jobs .lab-job-row').length,1);
  assert.equal(document.querySelector('[data-job-row=job-b] [data-job-rename]').hidden,true);
 },async(path,options)=>{
  if(isJobListPath(path))return apiResponse(jobs);
  if(cleanPath(path).endsWith('/jobs/job-a/rename')){
   renamed=JSON.parse(options.body);
   const record=jobs.find(job=>job.id==='job-a');
   Object.assign(record,{display_name:renamed.name,renamed_at:'2026-11-19T13:30:00Z'});
   return apiResponse({id:record.id,display_name:record.display_name,renamed_at:record.renamed_at});
  }
  if(cleanPath(path).endsWith('/jobs/delete')){
   body=JSON.parse(options.body);jobs=jobs.filter(job=>!body.job_ids.includes(job.id));
   return apiResponse({deleted:body.job_ids,evidence_retained:true});
  }
  if(path.includes('/records/jobs/')){const id=cleanPath(path).split('/').at(-1);return apiResponse(jobs.find(job=>job.id===id)||{});}
  return apiResponse(baseResponse(path));
 });
});

const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function labDOM(run,fetcher,getState=()=>null){
 const {document,window,Event}=dom('<button data-page="lab"></button><section id="lab-view"></section>');
 const before={fetch:globalThis.fetch,document:globalThis.document,window:globalThis.window,setTimeout:globalThis.setTimeout,clearTimeout:globalThis.clearTimeout,CustomEvent:globalThis.CustomEvent,FormData:globalThis.FormData};
 const timers=[];let nextTimer=0;
 Object.assign(globalThis,{document,window,CustomEvent:window.CustomEvent,setTimeout:fn=>{if(fn.name==='poll')timers.push(fn);return ++nextTimer;},clearTimeout:()=>{},FormData:class {constructor(form){this.form=form;}*[Symbol.iterator](){for(const n of this.form.querySelectorAll('[name]'))if(!n.disabled&&(n.type!=='checkbox'||n.checked))yield[n.name,n.value];}}});
 const proto=window.HTMLInputElement.prototype,checkedDescriptor=Object.getOwnPropertyDescriptor(proto,'checked');
 Object.defineProperty(proto,'checked',{configurable:true,get(){return this.hasAttribute('checked');},set(v){if(v)this.setAttribute('checked','');else this.removeAttribute('checked');}});
 globalThis.fetch=fetcher;
 try{const lab=initLab({getState});for(const form of document.querySelectorAll('form'))Object.defineProperty(form,'elements',{value:new Proxy({}, {get:(_,k)=>form.querySelector(`[name="${String(k)}"]`)})});await run({document,window,Event,lab,timers});}
 finally{if(checkedDescriptor)Object.defineProperty(proto,'checked',checkedDescriptor);else delete proto.checked;Object.assign(globalThis,before);}
}
const apiResponse=value=>({ok:true,json:async()=>value});
const errorResponse=(status,detail)=>({ok:false,status,json:async()=>({detail})});
const methodFixture={id:'method-'+'a'.repeat(24),name:'long model '.repeat(10),type:'Router',model:'fixture-model',harness:'workbench',router:[{model:'a',weight:80},{model:'b',weight:20}]};
const researchProtocols={
 'platform-catalog':{label:'平台目录评测',available:true,planning_available:true,benchmark_equivalent:false,runnable_items:1,total_items:2,reason:null},
 'official-protocol':{label:'官方协议评测',available:false,planning_available:false,benchmark_equivalent:false,profile:'isaacsim62-research',reason:'Isaac Sim 6.2 research 不等价官方 5.1；请配置官方运行时。'}
};
const researchCatalog=()=>({models:['panda'],scope:'平台目录',runtime:{profile:'isaacsim62-research',isaacsim_version:'6.2.0'},protocols:researchProtocols,
 items:[{key:'s/a',scene_id:'s',name:'a',suite:'s'},{key:'other/b',scene_id:'other',name:'b',suite:'other',supported:false,reason:'architecture fixture'}]});
function baseResponse(path){
 if(path.endsWith('/methods'))return {config_hash:'x',methods:[methodFixture]};
 if(path.includes('catalog?'))return {models:['panda'],scope:'平台目录',items:[{key:'s/a',scene_id:'s',name:'a',suite:'s'},{key:'other/b',scene_id:'other',name:'b',suite:'other',supported:false,reason:'architecture fixture'}]};
 return [];
}
test('evaluation is the default and exposes true version/matrix coverage including blocked tasks',async()=>{
 await labDOM(async({document,Event})=>{
  assert.equal(document.querySelector('[data-lab-pane=bench]').hidden,false);
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  assert.equal(document.querySelectorAll('[name=tasks]').length,2);
  assert.equal(document.querySelectorAll('[name=method_ids]').length,1);
  assert.match(document.querySelector('#lab-method-list').textContent,/a 80 \/ b 20/);
  assert.doesNotMatch(document.querySelector('#lab-method-list').textContent,/fixture-model/);
  assert.ok(document.querySelector('[data-method-action=rebind]'));
  const method=document.querySelector('[name=method_ids]');assert.equal(method.checked,true);method.checked=true;method.dispatchEvent(new Event('change',{bubbles:true}));
  assert.match(document.querySelector('#lab-coverage').textContent,/2 \/ 2 项任务/);
  assert.match(document.querySelector('.lab-eval-equation').textContent,/1 个方法×2 项任务×1 个种子=2 次执行/);
 },async path=>apiResponse(baseResponse(path)));
});
test('editing during plan freeze rejects the late plan and never posts evaluation',async()=>{
 let release;const posts=[];
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[name=method_ids]').checked=true;
  const form=document.querySelector('#lab-bench');form.dispatchEvent(new Event('submit',{cancelable:true}));await tick();
  form.querySelector('[name=seeds]').value='43';form.dispatchEvent(new Event('input',{bubbles:true}));
  release(apiResponse({id:'plan-fixture',selected_count:2,catalog_count:2,attempts:[]}));await tick();
  assert.equal(document.querySelector('#lab-evaluate').getAttribute('aria-disabled'),'true');assert.match(document.querySelector('#lab-message').textContent,/生成期间配置已变化/);assert.equal(posts.filter(p=>p.endsWith('/evaluate')).length,0);
 },async(path,options)=>{if(options.method==='POST')posts.push(path);if(path.endsWith('/plans')&&options.method==='POST')return await new Promise(resolve=>release=resolve);return apiResponse(baseResponse(path));});
});

test('plan request contains ordered methods and every seed from the visible execution queue',async()=>{
 let posted;
 const second={...methodFixture,id:'method-'+'b'.repeat(24),name:'配置 B'};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('.lab-eval-segments button:last-child').click();
  const inputs=[...document.querySelectorAll('[name=method_ids]')];inputs[1].checked=true;inputs[1].dispatchEvent(new Event('change',{bubbles:true}));
  document.querySelector(`[data-move-id="${second.id}"][data-delta="-1"]`).click();
  document.querySelector('.lab-seed-presets button:nth-child(2)').click();
  // Refreshing the library must not replace the user's explicit queue order.
  document.querySelector('#lab-refresh').click();await tick();await tick();
  document.querySelector('#lab-bench').dispatchEvent(new Event('submit',{cancelable:true}));await tick();
  assert.deepEqual(posted.method_ids,[second.id,methodFixture.id]);assert.deepEqual(posted.seeds,[42,43,44]);
  assert.equal(posted.execution_order,'method_first');assert.deepEqual(posted.tasks,['s/a','other/b']);
 },async(path,options)=>{
  if(path.endsWith('/methods'))return apiResponse({config_hash:'x',methods:[methodFixture,second]});
  if(path.endsWith('/plans')&&options?.method==='POST'){posted=JSON.parse(options.body);return apiResponse({id:'plan-fixture',spec:posted,attempts:[],selected_count:2});}
  return apiResponse(baseResponse(path));
 });
});
test('generating then explicitly starting the selected plan shows live progress',async()=>{
 const posts=[];let created=false;
 const job={id:'job-created',kind:'evaluation',status:'running',created_at:'2026-11-09T00:00:00Z',spec:{backend:'robodojo'},methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},aggregate:{planned:1,statuses:{loading:1}},attempts:[
  {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:42,status:'waiting_resource',phase:'resource_wait',resource_wait:{status:'waiting',engine:'robodojo',position:2,reason:'内存承诺超过主机总量，等待资源；保留主机余量。',started_at:Date.now()/1000-125,elapsed_s:1}}]};
 const state={lab:{job_id:'job-created',active:true},resource_requests:[{status:'waiting',engine:'robodojo',position:2,reason:'内存承诺超过主机总量，等待资源；保留主机余量。',started_at:Date.now()/1000-125,elapsed_s:1}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  const method=document.querySelector('[name=method_ids]');method.checked=true;method.dispatchEvent(new Event('change',{bubbles:true}));
  const button=document.querySelector('#lab-evaluate');assert.equal(button.disabled,true);
  document.querySelector('#lab-bench').dispatchEvent(new Event('submit',{cancelable:true}));await tick();await tick();
  assert.deepEqual(posts.map(path=>path.split('/').pop()),['plans']);assert.equal(button.disabled,false);button.click();
  for(let i=0;i<8;i++)await tick();
  assert.deepEqual(posts.map(path=>path.split('/').pop()),['plans','evaluate']);
  assert.equal(document.querySelector('[data-lab-tab=history]').getAttribute('aria-selected'),'true');
  assert.equal(document.querySelector('[data-lab-pane=history]').hidden,false);
  assert.ok(document.querySelector('#lab-jobs [data-job-id="job-created"]'));
  assert.match(document.querySelector('#lab-job-progress').textContent,/当前第 1 \/ 1 项/);
  assert.match(document.querySelector('#lab-job-progress').textContent,/等待仿真资源/);
  assert.match(document.querySelector('#lab-job-progress').textContent,/队列第 2 位/);
  assert.match(document.querySelector('#lab-job-progress').textContent,/已等待 2 分/);
  assert.match(document.querySelector('#lab-job-progress').textContent,/内存承诺超过主机总量/);
  assert.equal(document.querySelector('#lab-call-chart').hidden,false);
  assert.match(document.querySelector('#lab-call-chart').textContent,/等待仿真资源/);
  assert.match(document.querySelector('#lab-call-chart').textContent,/队列第 2 位/);
  assert.match(document.querySelector('#lab-call-chart').textContent,/内存承诺超过主机总量/);
  assert.doesNotMatch(document.querySelector('#lab-call-chart').textContent,/等待模型调用/);
 },async(path,options)=>{
  if(options.method==='POST')posts.push(path);
  if(path.endsWith('/plans')&&options.method==='POST')return apiResponse({id:'plan-created',selected_count:1,catalog_count:2,attempts:[{supported:true}]});
  if(path.endsWith('/evaluate')){created=true;return apiResponse(job);}
  if(cleanPath(path).endsWith('/jobs/job-created'))return apiResponse(job);
  if(isJobListPath(path))return apiResponse(created?[job]:[]);
  return apiResponse(baseResponse(path));
 },()=>created?state:null);
});
test('blocked start explains the missing method instead of swallowing the click',async()=>{
 let posts=0;
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  for(const input of document.querySelectorAll('[name=method_ids]')){input.checked=false;input.dispatchEvent(new Event('change',{bubbles:true}));}
  document.querySelector('#lab-evaluate').click();await tick();
  assert.match(document.querySelector('#lab-message').textContent,/请选择已生成的测评计划/);
  assert.equal(document.querySelector('#lab-evaluate').getAttribute('aria-disabled'),'true');
  assert.equal(posts,0);
 },async(path,options)=>{if(options.method==='POST')posts++;return apiResponse(baseResponse(path));});
});
test('suite selection/all never silently deletes blocked catalog rows',async()=>{
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('#lab-none').click();const suite=document.querySelector('#lab-suite');suite.value='other';suite.dispatchEvent(new Event('change'));document.querySelector('#lab-all').click();
  const scoped=[...document.querySelectorAll('[name=tasks]')];assert.equal(scoped.length,1);assert.equal(scoped[0].value,'other/b');assert.equal(scoped[0].checked,true);assert.match(scoped[0].parentElement.title,/architecture/);
  suite.value='';suite.dispatchEvent(new Event('change'));
  const all=[...document.querySelectorAll('[name=tasks]')];assert.equal(all.length,2);assert.equal(all[0].checked,false);assert.equal(all[1].value,'other/b');assert.match(all[1].parentElement.title,/architecture/);
 },async path=>apiResponse(baseResponse(path)));
});
test('official protocol is disabled and explains the 6.2 research boundary',async()=>{
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  const official=document.querySelector('#lab-bench [name=protocol] [value=official-protocol]');
  assert.equal(official.disabled,true);assert.match(official.textContent,/当前不可用/);
  const note=document.querySelector('#lab-protocol-note');
  assert.match(note.textContent,/isaacsim62-research/);assert.match(note.textContent,/官方协议不可用/);assert.match(note.textContent,/不等价/);assert.match(note.textContent,/平台目录结果不等价官方基准/);
 },async path=>apiResponse(path.includes('catalog?')?researchCatalog():baseResponse(path)));
});
test('stale official selection falls back to platform catalog without claiming equivalence',async()=>{
 const catalogs=[];
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  const protocol=document.querySelector('#lab-bench [name=protocol]');catalogs.length=0;
  protocol.value='official-protocol';protocol.dispatchEvent(new Event('change',{bubbles:true}));await tick();await tick();await tick();
  assert.equal(protocol.value,'platform-catalog');assert.equal(document.querySelector('#lab-bench [name=seeds]').value,'42');
  assert.ok(catalogs.some(path=>path.includes('protocol=official-protocol')));assert.ok(catalogs.some(path=>path.includes('protocol=platform-catalog')));
  assert.match(document.querySelector('#lab-message').textContent,/已切换为平台目录评测/);assert.match(document.querySelector('#lab-message').textContent,/不等价官方基准/);
  assert.equal(document.querySelector('#lab-adapter-panel').hidden,true);
 },async path=>{if(path.includes('catalog?'))catalogs.push(path);return apiResponse(path.includes('catalog?')?researchCatalog():baseResponse(path));});
});
test('all-blocked frozen plan never enables evaluation and keeps the reason visible',async()=>{
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  const method=document.querySelector('[name=method_ids]');method.checked=true;method.dispatchEvent(new Event('change',{bubbles:true}));
  document.querySelector('#lab-bench').dispatchEvent(new Event('submit',{cancelable:true}));await tick();await tick();
  assert.equal(document.querySelector('#lab-evaluate').getAttribute('aria-disabled'),'true');
  assert.match(document.querySelector('#lab-plan-note').textContent,/没有可运行尝试/);
  assert.match(document.querySelector('#lab-plan-library').textContent,/运行条件不足/);assert.match(document.querySelector('#lab-plan-library').textContent,/不等价/);assert.match(document.querySelector('#lab-plan-library').textContent,/deploy.py/);
 },async(path,options)=>{if(path.endsWith('/plans')&&options.method==='POST')return apiResponse({id:'plan-fixture',suite:'official-protocol',selected_count:2,catalog_count:2,attempts:[{supported:false,reason:'Isaac Sim 6.2 research 不等价官方 5.1；请配置官方运行时。'},{supported:false,reason:'该策略缺少 XPolicyLab deploy.py。'}]});return apiResponse(baseResponse(path));});
});
test('portal shared grid aligns header and all three page content types without transforms',async()=>{
 const css=await readFile(new URL('../web/portal/portal.css',import.meta.url),'utf8');const community=await readFile(new URL('../web/portal/community.css',import.meta.url),'utf8');
 assert.match(css,/--portal-width:1240px/);assert.match(css,/padding:0 max\(var\(--portal-gutter\),calc\(\(100% - var\(--portal-width\)\)\/2 \+ var\(--portal-gutter\)\)\)/);
 assert.match(community,/padding:28px var\(--portal-gutter\)/);
 for(const width of [1440,1072,740,390]){const padding=width<=620?20:width<=800?24:32;const content=(width-Math.min(width,1240))/2+padding;const header=Math.max(padding,(width-1240)/2+padding);assert.equal(header,content);assert.ok(width-2*content>0);}
});

test('method source only exposes relevant policy fields without saving or starting jobs',async()=>{
 const calls=[];
 await labDOM(async({document,Event})=>{
  assert.equal(document.querySelector('#lab-capture [data-field=policy_kind]').closest('section').parentElement.hidden,true);
  const mode=document.querySelector('#lab-capture [data-field=mode]');
  mode.value='policy';mode.dispatchEvent(new Event('change'));
  assert.equal(document.querySelector('#lab-capture [data-field=policy_kind]').closest('section').parentElement.hidden,false);
  mode.value='agent';mode.dispatchEvent(new Event('change'));
  assert.equal(document.querySelector('#lab-capture [data-field=policy_kind]').closest('section').parentElement.hidden,true);
  assert.deepEqual(calls,[['/api/model-api/catalog','GET']]);
 },async(path,options={})=>{calls.push([path,options.method||'GET']);return apiResponse(baseResponse(path));});
});

test('method cards expose the full recipe and edits create a selected child version',async()=>{
 const methodId=methodFixture.id,childId='method-'+'c'.repeat(24);
 const recipe={schema_version:'embodied-method-v1',name:methodFixture.name,mode:'agent',agent:{provider:'compatible',model:'fixture-model',harness:'workbench'},controller:{fixture_note:'source-only'}};
 const detail={...methodFixture,created_at:'2026-11-09T00:00:00Z',parent_id:null,evolution_generation:0,change_summary:'',model_revision_status:'declared_unverified',recipe};
 const child={...methodFixture,id:childId,name:'edited method',created_at:'2026-11-09T01:00:00Z',parent_id:methodId,evolution_generation:1,change_summary:'fixture edit',model_revision_status:'declared_unverified',recipe:{...recipe,name:'edited method',controller:{fixture_note:'child-only'}}};
 let methodState={config_hash:'x',methods:[methodFixture]},deriveBody=null;
 await labDOM(async({document})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  const view=document.querySelector('[data-method-action=view]');assert.ok(view);view.click();await tick();await tick();await tick();
  const panel=document.querySelector('#lab-method-detail');assert.equal(panel.hidden,false);assert.match(panel.textContent,/执行配置/);assert.match(panel.textContent,/fixture-model/);assert.equal(panel.querySelector('pre'),null);
  document.querySelector('[data-method-action=edit]').click();await tick();await tick();await tick();
  assert.match(panel.textContent,/编辑方法配置（派生新版本）/);assert.equal(document.querySelector('#lab-method-name').value,methodFixture.name);
  const limit=panel.querySelector('[data-field=timeout_s]');limit.setCustomValidity=()=>{};limit.value='300';limit.dispatchEvent(new document.defaultView.Event('input'));
  assert.equal(panel.querySelector('textarea[aria-label*="JSON"]'),null);
  document.querySelector('#lab-method-name').value='edited method';document.querySelector('#lab-method-change').value='fixture edit';
  document.querySelector('#lab-method-derive-save').click();await tick();await tick();await tick();await tick();
  assert.equal(deriveBody.name,'edited method');assert.equal(deriveBody.change_summary,'fixture edit');assert.equal(deriveBody.recipe.controller.fixture_note,'source-only');
  assert.equal(deriveBody.recipe.agent.timeout_s,300);assert.equal(recipe.agent.timeout_s,undefined);
  const childInput=document.querySelector(`[data-method-id="${childId}"] input`);assert.ok(childInput);assert.equal(childInput.checked,true);
  assert.equal(panel.dataset.methodId,childId);assert.match(document.querySelector('#lab-message').textContent,/已保存测评方法/);
 },async(path,options)=>{
  if(path.endsWith('/derive')){deriveBody=JSON.parse(options.body);methodState={config_hash:'x',methods:[child,methodFixture]};return apiResponse(child);}
  if(path.endsWith('/methods/'+methodId))return apiResponse(detail);
  if(path.endsWith('/methods'))return apiResponse(methodState);
  return apiResponse(baseResponse(path));
 });
});

test('opening method settings during initial loading is not silently dropped',async()=>{
 let release;const loading=new Promise(resolve=>{release=resolve;});
 const detail={...methodFixture,recipe:{mode:'agent',agent:{provider:'compatible',model:'fixture-model',timeout_s:120}}};
 await labDOM(async({document})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[data-method-action=edit]').click();
  assert.equal(document.querySelector('#lab-method-detail').hidden,true);
  release();for(let i=0;i<8;i++)await tick();
  const panel=document.querySelector('#lab-method-detail');
  assert.equal(panel.hidden,false);assert.equal(panel.dataset.mode,'edit');
  assert.equal(panel.querySelector('[data-field=timeout_s]').value,'120');
  assert.equal(panel.querySelector('.lab-method-version').hasAttribute('open'),false);
 },async path=>{
  if(path.includes('/catalog?'))await loading;
  if(path.endsWith('/methods/'+methodFixture.id))return apiResponse(detail);
  return apiResponse(baseResponse(path));
 });
});

test('method versions support multi-select deletion with inline confirmation',async()=>{
 let methodState={config_hash:'x',methods:[methodFixture]},body=null;
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  const remove=document.querySelector('#lab-methods-delete'),input=document.querySelector('[name=method_ids]');
  assert.equal(input.checked,true);assert.equal(remove.disabled,false);
  input.checked=false;input.dispatchEvent(new Event('change',{bubbles:true}));assert.equal(remove.disabled,true);
  document.querySelector('#lab-methods-all').click();assert.equal(input.checked,true);assert.equal(remove.disabled,false);
  remove.click();assert.match(remove.textContent,/确认删除 1 项/);
  remove.click();for(let i=0;i<4;i++)await tick();
  assert.deepEqual(body.method_ids,[methodFixture.id]);
  assert.match(document.querySelector('#lab-method-list').textContent,/尚无方法版本/);
  assert.equal(document.querySelector('#lab-methods-delete').disabled,true);
  assert.match(document.querySelector('#lab-message').textContent,/从测评方法库移除/);
 },async(path,options)=>{
  if(path.endsWith('/methods/delete')){body=JSON.parse(options.body);methodState={config_hash:'x',methods:[]};return apiResponse({deleted:body.method_ids,credentials_removed:true});}
  if(path.endsWith('/methods'))return apiResponse(methodState);
  return apiResponse(baseResponse(path));
 });
});

test('missing lab methods are never fetched or saved through workbench research',async()=>{
 const calls=[];
 await labDOM(async({document})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[data-method-action=view]').click();for(let i=0;i<4;i++)await tick();
  assert.equal(document.querySelector('#lab-method-detail').hidden,true);
  assert.equal(calls.some(path=>path.startsWith('/api/research/')),false);
 },async path=>{calls.push(path);return path.endsWith('/methods/'+methodFixture.id)?errorResponse(404,'测评方法不存在。'):apiResponse(baseResponse(path));});
});

test('running evaluation shows current attempt, tallies and inline errors',async()=>{
 const job={id:'job-eval',kind:'evaluation',status:'running',created_at:'2026-11-09T00:00:00Z',methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},aggregate:{planned:5,statuses:{completed:1,running:1,failed:1,blocked:1,not_run:1}},attempts:[
  {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:1,status:'completed',evaluation_valid:true,success:true,elapsed_s:3,timing:{inference_calls:3}},
  {method_id:methodFixture.id,key:'s/b',task_id:'b',seed:2,status:'running',phase:'policy_inference',round:4,run_id:'20261109T000000-abcdef0123',elapsed_s:12.5,timing:{inference_calls:2,active_calls:1}},
  {method_id:methodFixture.id,key:'s/c',task_id:'c',seed:3,status:'failed',error:'fixture failure',elapsed_s:5},
  {method_id:methodFixture.id,key:'s/d',task_id:'d',seed:4,status:'blocked',error:'blocked reason'},
  {method_id:methodFixture.id,key:'s/e',task_id:'e',seed:5,status:'not_run'}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  const row=document.querySelector('[data-job-id="job-eval"]');assert.match(row.textContent,/已处理 3 \/ 5/);row.dispatchEvent(new Event('click'));await tick();await tick();await tick();
  const progress=document.querySelector('#lab-job-progress');assert.equal(progress.hidden,false);assert.equal(progress.dataset.state,'failed');
  assert.match(progress.textContent,/已处理 3 \/ 5/);assert.match(progress.textContent,/当前第 2 \/ 5 项/);assert.match(progress.textContent,/Fixture Router/);assert.match(progress.textContent,/阶段 policy_inference/);assert.match(progress.textContent,/第 4 轮/);assert.match(progress.textContent,/模型调用 2 次/);assert.match(progress.textContent,/进行中 1/);
  assert.match(progress.textContent,/失败 1/);assert.match(progress.textContent,/阻塞 1/);assert.match(progress.textContent,/待运行 1/);assert.match(progress.textContent,/fixture failure/);assert.match(progress.textContent,/blocked reason/);
  document.querySelector('[data-evidence-view=attempts]').click();
  const attempts=[...document.querySelectorAll('tr[data-evidence-kind=attempts]')];assert.equal(attempts.length,5);
  document.querySelector('[data-evidence-detail="1"]').click();assert.match(document.querySelector('.evidence-facts').textContent,/模型调用2 次 · 1 次进行中/);
  for(const [i,expected] of [[2,'fixture failure'],[3,'blocked reason']]){
   document.querySelector('[data-evidence-detail="'+i+'"]').click();
   const disclosure=document.querySelector('.evidence-extra details[data-kind=error]');
   disclosure.setAttribute('open','');disclosure.dispatchEvent(new Event('toggle'));
   assert.match(disclosure.textContent,new RegExp(expected));
  }
 },async path=>apiResponse(path.includes('/api/runs/')?{total:1,rounds:[{round:4,status:'running',calls:[{call_id:'call-1',status:'running'}]}],session_calls:[]}:cleanPath(path).endsWith('/jobs/job-eval')?job:isJobListPath(path)?[job]:baseResponse(path)));
});
test('finished evaluation renders real benchmark bars and keeps wall-clock limits out of errors',async()=>{
 const job={id:'job-bench',kind:'evaluation',status:'completed',created_at:'2026-11-13T00:00:00Z',
  spec:{backend:'robodojo'},suite:'platform-catalog',benchmark_equivalent:false,
  methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},
  tasks:[{method_id:methodFixture.id,key:'s/a',task_id:'a',name:'a',successes:2,planned:4,executed:3,valid_evaluations:3,final_success_rate:2/3}],
  aggregate:{planned:4,executed:3,valid_evaluations:3,successes:2,unfinished:1,coverage_rate:.75,final_success_rate:null,completed_success_rate:2/3,cost_known_usd:null,cost_unknown_attempts:3},
  attempts:[
   {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:1,status:'completed',evaluation_valid:true,success:true},
   {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:2,status:'completed',evaluation_valid:true,success:false},
   {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:3,status:'timed_out',limit_reached:'max_wall_time',limit_s:60,error:'单任务墙钟预算已耗尽。'},
   {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:4,status:'not_run'}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-bench"]').dispatchEvent(new Event('click'));for(let i=0;i<4;i++)await tick();
  const chart=document.querySelector('#lab-benchmark-chart');
  assert.equal(chart.hidden,false);assert.match(chart.textContent,/基准实测/);assert.match(chart.textContent,/RoboDojo/);
  assert.match(chart.textContent,/Fixture Router/);assert.match(chart.textContent,/66\.7%/);
  assert.match(chart.textContent,/有效评价 3 \/ 4/);assert.match(chart.textContent,/时限 1/);
  assert.match(chart.textContent,/非官方等价/);
  const progress=document.querySelector('#lab-job-progress');
  assert.match(progress.textContent,/达到时限 1/);assert.doesNotMatch(progress.textContent,/错误与阻塞原因/);
  document.querySelector('[data-evidence-view=attempts]').click();
  document.querySelector('[data-evidence-detail="2"]').click();
  assert.match(document.querySelector('.evidence-reason').textContent,/本次未完成/);
 },async path=>apiResponse(cleanPath(path).endsWith('/jobs/job-bench')?job:isJobListPath(path)?[job]:baseResponse(path)));
});
test('finished evaluation task rows expose a one-task retest action',async()=>{
 const method_id=methodFixture.id;
 const job={id:'job-retest',kind:'evaluation',status:'completed',created_at:'2026-11-13T00:00:00Z',
  spec:{backend:'robodojo',robot:'arx_x5',max_steps:30,max_sim_time_s:60,max_wall_time_s:3600,record_video:false},
  suite:'platform-catalog',methods:{[method_id]:{recipe:{name:'Fixture Router'}}},
  tasks:[{method_id,key:'s/a',task_id:'a',name:'a',successes:0,planned:1,executed:1,valid_evaluations:1,final_success_rate:0}],
  attempts:[{method_id,key:'s/a',task_id:'a',seed:42,status:'failed',error:'fixture failure'}]};
 let body=null,created=false;
 const retested={...job,id:'job-retested',status:'completed',tasks:[],attempts:[],aggregate:{planned:1,executed:1,
  valid_evaluations:1,successes:0,unfinished:0,final_success_rate:0,completed_success_rate:0,
  cost_known_usd:null,cost_unknown_attempts:1}};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-retest"]').dispatchEvent(new Event('click'));for(let i=0;i<4;i++)await tick();
  const button=document.querySelector('.lab-retest');assert.ok(button);assert.equal(button.textContent,'重测');
  button.click();for(let i=0;i<5;i++)await tick();
  assert.deepEqual(body,{method_id,task_key:'s/a'});
  assert.match(document.querySelector('#lab-message').textContent,/重测作业/);
 },async(path,options)=>{
  if(cleanPath(path).endsWith('/jobs/job-retest/retest')){body=JSON.parse(options.body);created=true;return apiResponse(retested);}
  if(isJobListPath(path))return apiResponse(created?[job,retested]:[job]);
  if(path.includes('/records/jobs/'))return apiResponse(cleanPath(path).endsWith('/job-retested')?retested:job);
  return apiResponse(baseResponse(path));
 });
});
test('finished evaluation exposes an all-task retest action',async()=>{
 const method_id=methodFixture.id;
 const job={id:'job-retest-all',kind:'evaluation',status:'completed',created_at:'2026-11-13T00:00:00Z',
  spec:{backend:'robodojo',robot:'arx_x5',max_steps:30,max_sim_time_s:60,max_wall_time_s:3600,record_video:false},
  suite:'platform-catalog',methods:{[method_id]:{recipe:{name:'Fixture Router'}}},
  tasks:[{method_id,key:'s/a',task_id:'a',name:'a',successes:0,planned:1,executed:1,valid_evaluations:1,final_success_rate:0}],
  attempts:[{method_id,key:'s/a',task_id:'a',seed:42,status:'failed',error:'fixture failure'}]};
 let called=false;
 const retested={...job,id:'job-retested-all',status:'running',tasks:[],attempts:[]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-retest-all"]').dispatchEvent(new Event('click'));for(let i=0;i<4;i++)await tick();
  const button=document.querySelector('#lab-retest-all');assert.equal(button.hidden,false);assert.equal(button.textContent,'全部任务重测');
  button.click();for(let i=0;i<5;i++)await tick();
  assert.equal(called,true);
  assert.match(document.querySelector('#lab-message').textContent,/全部任务重测作业/);
 },async(path,options)=>{
  if(cleanPath(path).endsWith('/jobs/job-retest-all/retest-all')){called=true;return apiResponse(retested);}
  if(isJobListPath(path))return apiResponse([job,retested]);
  if(path.includes('/records/jobs/'))return apiResponse(cleanPath(path).endsWith('/job-retested-all')?retested:job);
  return apiResponse(baseResponse(path));
 });
});
test('finished evaluation exposes a failed-only retest action',async()=>{
 const method_id=methodFixture.id;
 const job={id:'job-retest-failed',kind:'evaluation',status:'completed',created_at:'2026-11-13T00:00:00Z',
  spec:{backend:'robodojo',robot:'arx_x5',max_steps:30,max_sim_time_s:60,max_wall_time_s:3600,record_video:false},
  suite:'platform-catalog',methods:{[method_id]:{recipe:{name:'Fixture Router'}}},
  tasks:[{method_id,key:'s/a',task_id:'a',name:'a',successes:0,planned:2,executed:2,valid_evaluations:1,final_success_rate:0}],
  attempts:[
   {method_id,key:'s/a',task_id:'a',seed:42,status:'failed',error:'fixture failure'},
   {method_id,key:'s/a',task_id:'a',seed:43,status:'timed_out',limit_reached:'max_wall_time',error:'单任务墙钟预算已耗尽。'}]};
 let called=false;
 const retested={...job,id:'job-retested-failed',status:'running',tasks:[],attempts:[]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-retest-failed"]').dispatchEvent(new Event('click'));for(let i=0;i<4;i++)await tick();
  const button=document.querySelector('#lab-retest-failed');assert.equal(button.hidden,false);assert.equal(button.textContent,'仅重测报错任务');
  button.click();for(let i=0;i<5;i++)await tick();
  assert.equal(called,true);
  assert.match(document.querySelector('#lab-message').textContent,/报错任务重测作业/);
 },async(path,options)=>{
  if(cleanPath(path).endsWith('/jobs/job-retest-failed/retest-failed')){called=true;return apiResponse(retested);}
  if(isJobListPath(path))return apiResponse([job,retested]);
  if(path.includes('/records/jobs/'))return apiResponse(cleanPath(path).endsWith('/job-retested-failed')?retested:job);
  return apiResponse(baseResponse(path));
 });
});
test('wall-clock and blocked attempts do not expose failed-only retest',async()=>{
 const method_id=methodFixture.id;
 const job={id:'job-limit-only',kind:'evaluation',status:'completed',created_at:'2026-11-13T00:00:00Z',
  spec:{backend:'robodojo',robot:'arx_x5',max_steps:30,max_sim_time_s:60,max_wall_time_s:3600,record_video:false},
  suite:'platform-catalog',methods:{[method_id]:{recipe:{name:'Fixture Router'}}},
  tasks:[{method_id,key:'s/a',task_id:'a',name:'a',successes:0,planned:2,executed:2,valid_evaluations:0,final_success_rate:null}],
  attempts:[
   {method_id,key:'s/a',task_id:'a',seed:42,status:'timed_out',limit_reached:'max_wall_time',error:'单任务墙钟预算已耗尽。'},
   {method_id,key:'s/a',task_id:'a',seed:43,status:'blocked',error:'运行条件不足'}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-limit-only"]').dispatchEvent(new Event('click'));for(let i=0;i<4;i++)await tick();
  assert.equal(document.querySelector('#lab-retest-failed').hidden,true);
 },async path=>apiResponse(path.includes('/records/jobs/')?job:isJobListPath(path)?[job]:baseResponse(path)));
});

test('live evaluation view uses the evaluation run observation instead of the workbench stream',async()=>{
 const run='run-live-eval';
 const job={id:'job-live',kind:'evaluation',status:'running',created_at:'2026-11-09T00:00:00Z',methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},attempts:[
  {method_id:methodFixture.id,key:'s/live',task_id:'live-task',seed:42,status:'running',run_id:run,round:3}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-live"]').dispatchEvent(new Event('click'));
  for(let i=0;i<6;i++)await tick();
  const panel=document.querySelector('#lab-live-panel'),image=document.querySelector('#lab-live-image');
  assert.equal(panel.hidden,false);
  assert.match(image.getAttribute('src'),new RegExp(`/api/runs/${run}/artifact/observations/000003/head\\.jpg`));
  assert.doesNotMatch(image.getAttribute('src'),/\/api\/stream/);
  assert.match(document.querySelector('#lab-live-caption').textContent,/live-task/);
 },async path=>{
  if(path.includes('/artifact/observations/manifest.jsonl'))return {ok:true,status:200,text:async()=>JSON.stringify({round:3,cameras:[{name:'head',image_ref:'observations/000003/head.jpg'}]})+'\n'};
  if(path.includes('/api/runs/'))return apiResponse({total:0,rounds:[],preparation_calls:[],session_calls:[]});
  return apiResponse(cleanPath(path).endsWith('/jobs/job-live')?job:isJobListPath(path)?[job]:baseResponse(path));
 });
});

test('expanded task and evidence panels keep their state when live usage refreshes',async()=>{
 const method_id=methodFixture.id;
 const job={id:'job-open-state',kind:'evaluation',status:'completed',created_at:'2026-11-09T00:00:00Z',methods:{[method_id]:{recipe:{name:'Fixture Router'}}},
  tasks:Array.from({length:9},(_,i)=>({method_id,key:`s/t${i}`,task_id:`t${i}`,successes:0,planned:1,executed:0,valid_evaluations:0})),
  attempts:Array.from({length:7},(_,i)=>({method_id,key:`s/t${i}`,task_id:`t${i}`,seed:i,status:'not_run',official_results:i===0?{valid_episodes:0}:null}))};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-open-state"]').dispatchEvent(new Event('click'));for(let i=0;i<4;i++)await tick();
  document.querySelector('[data-evidence-view=attempts]').click();
  document.querySelector('[data-evidence-detail="0"]').click();
  const official=document.querySelector('.evidence-extra details[data-kind=official]');official.open=true;
  document.querySelector('[data-job-id="job-open-state"]').dispatchEvent(new Event('click'));for(let i=0;i<4;i++)await tick();
  assert.equal(document.querySelector('[data-evidence-view=attempts]').getAttribute('aria-selected'),'true');
  assert.equal(document.querySelector('[data-evidence-detail="0"]').getAttribute('aria-expanded'),'true');
  assert.equal(document.querySelector('.evidence-extra details[data-kind=official]'),official);
  assert.equal(official.open,true);
 },async path=>apiResponse(cleanPath(path).endsWith('/jobs/job-open-state')?job:isJobListPath(path)?[job]:baseResponse(path)));
});
test('polling unchanged live evidence preserves image, progress and result nodes',async()=>{
 const run='run-stable-live';
 const job={id:'job-stable',kind:'evaluation',status:'running',created_at:'2026-11-13T00:00:00Z',
  spec:{backend:'robodojo'},methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},
  aggregate:{planned:1,executed:1,valid_evaluations:0,successes:0,unfinished:1,coverage_rate:1},
  tasks:[{method_id:methodFixture.id,key:'s/live',successes:0,planned:1,executed:1,valid_evaluations:0}],
  attempts:[{method_id:methodFixture.id,key:'s/live',task_id:'live-task',seed:42,status:'running',run_id:run,round:3}]};
 await labDOM(async({document,Event,timers})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-stable"]').dispatchEvent(new Event('click'));for(let i=0;i<8;i++)await tick();
  const image=document.querySelector('#lab-live-image');image.dataset.loaded='true';document.querySelector('#lab-live-placeholder').hidden=true;
  const src=image.getAttribute('src');assert.ok(src);
  const progress=document.querySelector('.lab-progress-current'),attempt=document.querySelector('.evidence-table tbody>tr'),summary=document.querySelector('.lab-summary-grid'),chart=document.querySelector('#lab-benchmark-chart');
  const poll=timers.at(-1);await poll();for(let i=0;i<8;i++)await tick();
  assert.equal(image.getAttribute('src'),src,'same observation reference is not reloaded');
  assert.equal(image.dataset.loaded,'true','the previous decoded frame stays visible');
  assert.equal(document.querySelector('.lab-progress-current'),progress);
  assert.equal(document.querySelector('.evidence-table tbody>tr'),attempt);
  assert.equal(document.querySelector('.lab-summary-grid'),summary);
  assert.equal(document.querySelector('#lab-benchmark-chart'),chart);
 },async path=>{
  if(path.includes('/artifact/observations/manifest.jsonl'))return {ok:true,status:200,text:async()=>JSON.stringify({round:3,cameras:[{name:'head',image_ref:'observations/000003/head.jpg'}]})+'\n'};
  if(path.includes('/api/runs/'))return apiResponse({total:0,rounds:[],preparation_calls:[],session_calls:[]});
  return apiResponse(cleanPath(path).endsWith('/jobs/job-stable')?job:isJobListPath(path)?[job]:baseResponse(path));
 });
});

test('model usage chart keeps session calls separate from action rounds',async()=>{
 const run='20261109T000000-abcdef0123';
 const job={id:'job-calls',kind:'evaluation',status:'running',created_at:'2026-11-09T00:00:00Z',methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},attempts:[
  {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:1,status:'running',phase:'policy_inference',round:2,run_id:run,timing:{inference_calls:3,active_calls:1}}]};
 const rounds={total:2,preparation_calls:[{call_id:'prep-1',status:'complete'}],session_calls:[{call_id:'session-1',status:'complete'}],rounds:[
  {round:2,status:'running',calls:[{call_id:'r2a',status:'running'}]},
  {round:1,status:'complete',calls:[{call_id:'r1a',status:'complete'},{call_id:'r1b',status:'complete'}]}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-calls"]').dispatchEvent(new Event('click'));
  for(let i=0;i<5;i++)await tick();
  const chart=document.querySelector('#lab-call-chart');assert.equal(chart.hidden,false);
  assert.match(chart.textContent,/模型调用与用量/);assert.match(chart.textContent,/调用次数/);assert.match(chart.textContent,/Token 用量/);assert.match(chart.textContent,/实时/);assert.match(chart.textContent,/会话 1/);
  const models=[...chart.querySelectorAll('.lab-usage-models li')];assert.equal(models.length,1);assert.match(models[0].textContent,/5 次/);
  assert.equal(chart.querySelectorAll('.lab-usage-plot[data-field=calls]').length,1);
  assert.equal(chart.querySelectorAll('.lab-usage-plot[data-field=tokens]').length,0);
  assert.equal(chart.querySelector('.lab-usage-view-switch [data-view=time]').disabled,true);
  assert.equal(chart.querySelector('.lab-usage-view-switch [data-view=calls]').getAttribute('aria-pressed'),'true');
  assert.equal(chart.querySelector('[role=tabpanel][data-metric=calls]').hidden,false);
  assert.equal(chart.querySelector('[role=tabpanel][data-metric=tokens]').hidden,true);
 },async path=>apiResponse(path.includes('/api/runs/')?rounds:cleanPath(path).endsWith('/jobs/job-calls')?job:isJobListPath(path)?[job]:baseResponse(path)));
});

test('model usage chart separates router models by tokens and calls over task time',async()=>{
 const run='20261109T000000-router01',paths=[];
 const job={id:'job-usage',kind:'evaluation',status:'running',created_at:'2026-11-09T00:00:00Z',methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},attempts:[
  {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:1,status:'running',run_id:run,timing:{inference_calls:3,active_calls:1}}]};
 const base=Date.now()-30000,at=offset=>new Date(base+offset*1000).toISOString();
 const call=(id,model,start,input,output,status='complete',target=null)=>({call_id:id,status,model,started_at:start,ended_at:input==null?null:new Date(Date.parse(start)+2000).toISOString(),input_tokens:input,output_tokens:output,probability_router:target?{target_id:target}:null});
 const rounds={total:2,active:true,preparation_calls:[],session_calls:[],rounds:[
  {round:1,status:'complete',calls:[
   call('q1','qwen3.8-flash',at(0),100,50,'complete','qwen'),
   call('d1','deepseek-v3.2',at(12),200,100,'complete','deepseek')]},
  {round:2,status:'running',calls:[call('q2','qwen3.8-flash',at(24),null,null,'running','qwen')]}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-usage"]').dispatchEvent(new Event('click'));
  for(let i=0;i<6;i++)await tick();
  const chart=document.querySelector('#lab-call-chart');
  assert.match(chart.textContent,/Token 用量/);assert.match(chart.textContent,/调用次数/);
  assert.ok(paths.some(path=>path.includes('/rounds?limit=200&offset=0')));
  const chips=[...chart.querySelectorAll('.lab-usage-models li')];
  assert.equal(chips.length,2);assert.match(chips.map(node=>node.textContent).join(' '),/qwen3\.8-flash/);assert.match(chips.map(node=>node.textContent).join(' '),/deepseek-v3\.2/);
  assert.match(chips.find(node=>node.textContent.includes('deepseek'))?.textContent||'',/300 tokens/);
  assert.equal(chart.querySelectorAll('.lab-usage-kpis>div').length,4);
  const tokenSegments=[...chart.querySelectorAll('.lab-usage-plot[data-field=tokens] .lab-usage-segment')];
  const callSegments=[...chart.querySelectorAll('.lab-usage-plot[data-field=calls] .lab-usage-segment')];
  assert.equal(tokenSegments.length,2);assert.equal(callSegments.length,3);
  assert.ok(new Set(tokenSegments.map(node=>node.style.background)).size>=2);
  assert.match(chart.textContent,/1 次待返回/);assert.match(chart.textContent,/1 次进行中/);
  assert.equal(chart.querySelector('.lab-usage-view-switch [data-view=time]').getAttribute('aria-pressed'),'true');
  const requests=paths.length;
  assert.equal(chart.querySelectorAll('[role=tabpanel]:not([hidden])').length,1);
  assert.equal(chart.querySelector('[role=tabpanel][data-metric=tokens]').hidden,false);
  chart.querySelector('[role=tab][data-metric=calls]').click();
  assert.equal(chart.querySelector('[role=tabpanel][data-metric=calls]').hidden,false);
  assert.equal(chart.querySelector('[role=tabpanel][data-metric=tokens]').hidden,true);
  assert.equal(paths.length,requests,'switching the visible metric is local');
  const shares=chips.map(node=>parseFloat(node.querySelector('.lab-usage-model-bar span').style.width));
  assert.ok(Math.abs(shares.reduce((a,b)=>a+b,0)-100)<1e-8,'model shares divide the known total, not the largest model');
  assert.equal(chips.find(node=>node.textContent.includes('deepseek')).querySelector('.lab-usage-model-values strong').textContent,'66.7%');
  chart.querySelector('.lab-usage-view-switch [data-view=calls]').click();
  assert.equal(chart.querySelector('.lab-usage-view-switch [data-view=calls]').getAttribute('aria-pressed'),'true');
  assert.equal(chart.querySelectorAll('.lab-usage-plot[data-axis=calls]').length,2);
  assert.deepEqual([...chart.querySelectorAll('.lab-usage-plot[data-field=tokens] .lab-usage-label')].map(node=>node.textContent),['#1','#2','#3']);
  assert.equal(paths.length,requests);
  assert.equal(chart.querySelector('[role=tab][data-metric=calls]').getAttribute('aria-selected'),'true','metric selection survives axis redraw');
  assert.equal(chart.querySelectorAll('.lab-usage-grid').length,2);
  assert.equal(chart.querySelector('.lab-usage-column').getAttribute('aria-label'),chart.querySelector('.lab-usage-column').title);
 },async path=>{if(path.includes('/api/runs/'))paths.push(path);return apiResponse(path.includes('/api/runs/')?rounds:cleanPath(path).endsWith('/jobs/job-usage')?job:isJobListPath(path)?[job]:baseResponse(path));});
});

test('a live session call settles inline on the final read even when the job ends mid-fetch',async()=>{
 const job={id:'job-close-call',kind:'evaluation',status:'running',methods:{},attempts:[{method_id:'m',task_id:'a',seed:42,status:'running',run_id:'run-closing'}]};
 let finish,reads=0;
 await labDOM(async({document,Event,timers})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-close-call"]').dispatchEvent(new Event('click'));
  for(let i=0;i<4;i++)await tick();
  assert.equal(reads,1);
  job.status='completed';job.attempts[0].status='completed';await timers.at(-1)();
  for(let i=0;i<3;i++)await tick();
  finish();for(let i=0;i<8;i++)await tick();
  const chart=document.querySelector('#lab-call-chart');
  assert.equal(reads,2);
  assert.equal(chart.querySelector('.lab-usage-kpis>div:nth-child(2) strong').textContent,'19');
  assert.match(chart.textContent,/所有调用均已返回/);assert.doesNotMatch(chart.textContent,/实时更新|次待返回/);
 },async path=>{
  if(path.includes('/api/runs/')&&path.includes('/rounds')){
   const live=++reads===1;if(live)await new Promise(resolve=>finish=resolve);
   return apiResponse({total:0,active:live,rounds:[],session_calls:[{call_id:'native-session',model:'qwen4-max',status:live?'running':'complete',total_tokens:live?null:19}]});
  }
  return apiResponse(cleanPath(path).endsWith('/jobs/job-close-call')?structuredClone(job):isJobListPath(path)?[structuredClone(job)]:baseResponse(path));
 });
});

test('usage dashboard keeps recorded zero separate from missing usage and persists the chosen metric on polling',async()=>{
 const job={id:'job-zero-usage',kind:'evaluation',status:'running',created_at:'2026-11-09T00:00:00Z',methods:{[methodFixture.id]:{recipe:{name:'Fixture'}}},attempts:[{method_id:methodFixture.id,task_id:'a',seed:1,status:'running',run_id:'run-zero'}]};
 const rounds={total:1,active:true,preparation_calls:[],session_calls:[],rounds:[{round:1,status:'running',calls:[{call_id:'zero',model:'known-zero',status:'complete',input_tokens:0,output_tokens:0},{call_id:'pending',model:'missing',status:'running'}]}]};
 await labDOM(async({document,Event,timers})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-zero-usage"]').dispatchEvent(new Event('click'));for(let i=0;i<7;i++)await tick();
  const chart=document.querySelector('#lab-call-chart'),kpis=chart.querySelectorAll('.lab-usage-kpis>div');
  assert.equal(kpis[1].querySelector('strong').textContent,'0');
  assert.match(chart.querySelector('[data-metric=tokens][role=tabpanel]').textContent,/用量为 0/);
  const models=[...chart.querySelectorAll('.lab-usage-models li')];
  assert.match(models.find(node=>node.textContent.includes('known-zero')).textContent,/0 tokens/);
  assert.match(models.find(node=>node.textContent.includes('missing')).textContent,/等待用量/);
  chart.querySelector('[data-metric=calls][role=tab]').click();
  const poll=timers.at(-1);await poll();for(let i=0;i<7;i++)await tick();
  assert.equal(chart.querySelector('[data-metric=calls][role=tabpanel]').hidden,false);
  assert.equal(chart.querySelectorAll('[role=tabpanel]:not([hidden])').length,1);
  assert.equal(chart.querySelector('[data-metric=calls][role=tab]').getAttribute('aria-selected'),'true');
 },async path=>apiResponse(path.includes('/api/runs/')?rounds:path.includes('/records/jobs/')?job:isJobListPath(path)?[job]:baseResponse(path)));
});

test('running evaluation KPI uses live call costs before the attempt settles',async()=>{
 const run='20261113T125016-livecost',started=new Date(Date.now()-5000).toISOString();
 const job={id:'job-live-cost',kind:'evaluation',status:'running',created_at:'2026-11-13T12:50:00Z',methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},aggregate:{planned:1,statuses:{running:1},cost_known_usd:null,cost_unknown_attempts:1},attempts:[
  {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:1,status:'running',run_id:run}]};
 const cost=(amount,missing=0)=>({status:missing?'unavailable':'complete',known_amount_available:!missing,known_amount_usd:amount,amount_usd:missing?null:amount,missing_calls:missing});
 const rounds={total:1,active:true,preparation_calls:[],session_calls:[],rounds:[{round:1,status:'running',calls:[
  {call_id:'paid-1',status:'complete',model:'qwen3.8-flash',started_at:started,ended_at:started,input_tokens:10,output_tokens:2,cost:cost(.001)},
  {call_id:'paid-2',status:'complete',model:'deepseek-flash',started_at:started,ended_at:started,input_tokens:10,output_tokens:2,cost:cost(.002)},
  {call_id:'unknown',status:'cancelled',model:'qwen3.8-flash',started_at:started,cost:cost(0,1)}]}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-live-cost"]').dispatchEvent(new Event('click'));
  for(let i=0;i<7;i++)await tick();
  const summary=document.querySelector('#lab-job-summary').textContent;
  assert.match(summary,/≈ USD 0\.003000/);
  assert.match(summary,/实时 · 2 次已计价 \/ 1 次费用待确认/);assert.match(summary,/本次测评累计费用/);
 },async path=>apiResponse(path.includes('/api/runs/')?rounds:cleanPath(path).endsWith('/jobs/job-live-cost')?job:isJobListPath(path)?[job]:baseResponse(path)));
});

test('model usage aggregates every executed attempt in the whole evaluation job',async()=>{
 const paths=[],base=Date.now()-20000,at=offset=>new Date(base+offset*1000).toISOString();
 const job={id:'job-multi-run',kind:'evaluation',status:'running',created_at:'2026-11-09T00:00:00Z',methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},attempts:[
  {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:1,status:'completed',run_id:'run-a'},
  {method_id:methodFixture.id,key:'s/b',task_id:'b',seed:2,status:'running',run_id:'run-b'}]};
 const runData=id=>({total:1,active:id==='run-b',preparation_calls:[],session_calls:[],rounds:[{round:1,status:id==='run-b'?'running':'complete',calls:[{
  call_id:id+'-call',status:id==='run-b'?'running':'complete',model:id==='run-a'?'qwen-a':'deepseek-b',
  started_at:at(id==='run-a'?0:8),input_tokens:10,output_tokens:5,cost:{known_amount_available:true,known_amount_usd:id==='run-a'?.1:.2}}]}]});
 await labDOM(async({document,Event})=>{
  let costSnapshot;document.addEventListener('tieract:lab-costs',event=>costSnapshot=event.detail);
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-multi-run"]').dispatchEvent(new Event('click'));
  for(let i=0;i<7;i++)await tick();
  const chart=document.querySelector('#lab-call-chart'),text=chart.textContent;
  assert.match(text,/qwen-a/);assert.match(text,/deepseek-b/);assert.match(text,/调用次数2/);
  assert.ok(paths.some(path=>path.includes('/runs/run-a/rounds')));
  assert.ok(paths.some(path=>path.includes('/runs/run-b/rounds')));
  assert.equal(chart.querySelectorAll('.lab-usage-models li').length,2);
  assert.equal(chart.querySelectorAll('.lab-usage-plot[data-field=calls] .lab-usage-segment').length,2);
  assert.equal(costSnapshot.jobId,'job-multi-run');assert.equal(costSnapshot.runs['run-a'].summary.amount,.1);assert.equal(costSnapshot.runs['run-b'].summary.amount,.2);
 },async path=>{if(path.includes('/api/runs/')){paths.push(path);const id=path.includes('/runs/run-a/')?'run-a':'run-b';return apiResponse(runData(id));}return apiResponse(cleanPath(path).endsWith('/jobs/job-multi-run')?job:isJobListPath(path)?[job]:baseResponse(path));});
});

test('call chart failure leaves evaluation attempts visible',async()=>{
 const run='20261109T000000-abcdef0123';
 const job={id:'job-call-error',kind:'evaluation',status:'running',created_at:'2026-11-09T00:00:00Z',methods:{[methodFixture.id]:{recipe:{name:'Fixture Router'}}},attempts:[
  {method_id:methodFixture.id,key:'s/a',task_id:'a',seed:1,status:'running',run_id:run,timing:{inference_calls:1}}]};
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-call-error"]').dispatchEvent(new Event('click'));
  for(let i=0;i<5;i++)await tick();
  assert.match(document.querySelector('#lab-call-chart').textContent,/调用记录读取失败/);
  document.querySelector('[data-evidence-detail="0"]').click();
  assert.match(document.querySelector('.evidence-facts').textContent,/模型调用1 次/);
 },async path=>{if(path.includes('/api/runs/'))throw Error('fixture call log unavailable');return apiResponse(cleanPath(path).endsWith('/jobs/job-call-error')?job:isJobListPath(path)?[job]:baseResponse(path));});
});

test('live usage endpoint avoids round history and does not mask permission or network errors',async()=>{
 const ids=['ok','forbidden','offline'],legacy=[];
 const job={id:'job-compact-evidence',kind:'evaluation',status:'completed',
  methods:{[methodFixture.id]:{recipe:{name:'Fixture'}}},
  attempts:ids.map((run_id,i)=>({method_id:methodFixture.id,key:`s/${i}`,task_id:`t${i}`,seed:42,status:'completed',run_id}))};
 const requested=[];
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-compact-evidence"]').dispatchEvent(new Event('click'));
  for(let i=0;i<8;i++)await tick();
  assert.deepEqual([...requested].sort(),[...ids].sort());
  assert.deepEqual(legacy,[]);
  assert.equal(document.querySelector('#lab-call-chart').dataset.state,'stale');
  assert.match(document.querySelector('#lab-call-chart').textContent,/部分记录暂未更新/);
 },async path=>{
  if(path.startsWith('/api/lab/runs/')){
   const id=path.split('/').at(-2);requested.push(id);
   if(id==='forbidden')return errorResponse(403,'禁止读取');
   if(id==='offline')throw Error('断连');
   return apiResponse({compact:true,view:'usage',rounds:[{round:1,calls:[{call_id:'call',model:'A',total_tokens:3}]}]});
  }
  if(path.startsWith('/api/runs/')&&path.includes('/rounds?'))legacy.push(path);
  return apiResponse(cleanPath(path).endsWith('/jobs/job-compact-evidence')?job:isJobListPath(path)?[job]:baseResponse(path));
 });
});

test('old-deployment usage reads all 2,011 rounds despite an overlapping growing page and probes once',async()=>{
 const count=2011,ids=['long','short'];
 const data=Array.from({length:count},(_,i)=>({round:count-i,calls:[{call_id:`c${count-i}`,status:'complete',model:'A',total_tokens:1}]}));
 const job={id:'job-usage-pages',kind:'evaluation',status:'completed',
  methods:{[methodFixture.id]:{recipe:{name:'Fixture'}}},
  attempts:ids.map((run_id,i)=>({method_id:methodFixture.id,key:`s/${i}`,task_id:`t${i}`,seed:42,status:'completed',run_id}))};
 let probes=0;const offsets=[];
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-usage-pages"]').dispatchEvent(new Event('click'));
  for(let i=0;i<10;i++)await tick();
  const chart=document.querySelector('#lab-call-chart');
  assert.equal(probes,1);assert.equal(offsets.at(-1),2000);
  assert.equal(chart.querySelector('.lab-usage-kpis strong').textContent.replace(/,/g,''),String(count+2));
 },async path=>{
  if(path.startsWith('/api/lab/runs/')){probes++;return errorResponse(404,'Not Found');}
  if(path.startsWith('/api/runs/')&&path.includes('/rounds?')){
   if(path.includes('/short/'))return apiResponse({total:1,rounds:[{round:1,calls:[{call_id:'short',model:'B',total_tokens:1}]}]});
   const offset=Number(new URL(path,'https://fixture.local').searchParams.get('offset'));offsets.push(offset);
   const rows=offset>0?[{round:count+1,calls:[]},...data]:data;
   return apiResponse({total:rows.length,rounds:rows.slice(offset,offset+200),
    session_calls:[{call_id:'repeated-session',usage_scope:'harness_session',model:'A',total_tokens:1}]});
  }
  return apiResponse(cleanPath(path).endsWith('/jobs/job-usage-pages')?job:isJobListPath(path)?[job]:baseResponse(path));
 });
});

test('large evaluation history loads at most two run payloads concurrently and counts every run',async()=>{
 const ids=Array.from({length:6},(_,i)=>`memory-run-${i}`),pending=[],paths=[];
 const job={id:'job-memory',kind:'evaluation',status:'completed',methods:{[methodFixture.id]:{recipe:{name:'Fixture'}}},attempts:ids.map((run_id,i)=>({method_id:methodFixture.id,key:`s/${i}`,task_id:`t${i}`,seed:i,status:'completed',run_id}))};
 let active=0,peak=0;
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-memory"]').dispatchEvent(new Event('click'));
  for(let i=0;i<4;i++)await tick();assert.equal(pending.length,2);
  for(let batch=0;batch<3;batch++){
   const rows=pending.splice(0);assert.equal(rows.length,2);
   for(const done of rows)done();for(let i=0;i<5;i++)await tick();
  }
  assert.equal(peak,2);assert.equal(active,0);assert.equal(paths.length,6);
  assert.match(document.querySelector('#lab-call-chart').textContent,/调用次数6/);
 },async path=>{
  if(path.includes('/api/runs/')&&path.includes('/rounds')){
   paths.push(path);active++;peak=Math.max(peak,active);
   await new Promise(resolve=>pending.push(()=>{active--;resolve();}));
   return apiResponse({total:1,rounds:[{round:1,status:'complete',calls:[{call_id:path,model:'Test',status:'complete',total_tokens:3}]}]});
  }
  return apiResponse(cleanPath(path).endsWith('/jobs/job-memory')?job:isJobListPath(path)?[job]:baseResponse(path));
 });
});

test('switching jobs aborts old history reads and ignores late payloads',async()=>{
 const make=(id,count)=>({id,kind:'evaluation',status:'completed',methods:{[methodFixture.id]:{recipe:{name:'Fixture'}}},attempts:Array.from({length:count},(_,i)=>({method_id:methodFixture.id,key:`s/${i}`,task_id:`t${i}`,seed:i,status:'completed',run_id:`${id}-${i}`}))});
 const a=make('job-old',6),b=make('job-new',1),old=[],paths=[];let snapshot;
 await labDOM(async({document,Event})=>{
  document.addEventListener('tieract:lab-costs',event=>snapshot=event.detail);
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();await tick();await tick();
  document.querySelector('[data-job-id="job-old"]').dispatchEvent(new Event('click'));for(let i=0;i<4;i++)await tick();assert.equal(old.length,2);
  document.querySelector('[data-job-id="job-new"]').dispatchEvent(new Event('click'));for(let i=0;i<5;i++)await tick();
  assert.ok(old.every(item=>item.signal.aborted));
  for(const item of old)item.resolve();for(let i=0;i<6;i++)await tick();
  assert.equal(paths.filter(path=>path.includes('/job-old-')).length,2,'superseded queue must not fetch more runs');
  assert.equal(snapshot.jobId,'job-new');assert.deepEqual(Object.keys(snapshot.runs),['job-new-0']);
  assert.match(document.querySelector('#lab-call-chart').textContent,/New model/);
  assert.doesNotMatch(document.querySelector('#lab-call-chart').textContent,/Old model/);
 },async(path,options)=>{
  if(path.includes('/api/runs/')&&path.includes('/rounds')){
   paths.push(path);const stale=path.includes('/job-old-');
   if(stale)await new Promise(resolve=>old.push({resolve,signal:options.signal})); // Deliberately ignore cancellation to test the race guard.
   return apiResponse({total:1,rounds:[{round:1,status:'complete',calls:[{call_id:path,model:stale?'Old model':'New model',status:'complete',total_tokens:3,cost:{amount_usd:.1}}]}]});
  }
  return apiResponse(cleanPath(path).endsWith('/jobs/job-old')?a:cleanPath(path).endsWith('/jobs/job-new')?b:isJobListPath(path)?[a,b]:baseResponse(path));
 });
});

test('collapsed execution settings still submit full budget and exact matrix',async()=>{
 let body;
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[name=method_ids]').checked=true;
  const form=document.querySelector('#lab-bench');
  assert.equal(form.querySelector('.lab-budget').hasAttribute('open'),false);
  form.elements.record_video.checked=true;
  form.dispatchEvent(new Event('submit',{cancelable:true}));await tick();
  assert.deepEqual(body.method_ids,[methodFixture.id]);
  assert.deepEqual(body.tasks,['s/a','other/b']);
  assert.deepEqual(body.seeds,[42]);
  assert.equal(body.max_steps,30);
  assert.equal(body.max_sim_time_s,60);
  assert.equal(body.max_wall_time_s,3600);
  assert.equal(body.record_video,true);
  assert.equal(document.querySelector('#lab-evaluate').disabled,false);
 },async(path,options)=>{if(path.endsWith('/plans')&&options.method==='POST'){body=JSON.parse(options.body);return apiResponse({id:'plan-fixture',selected_count:2,catalog_count:2,attempts:[{},{}]});}return apiResponse(baseResponse(path));});
});

test('Lab first entry shows indeterminate catalog/history wait and coalesces rapid navigation',async()=>{
 let release;const gate=new Promise(resolve=>release=resolve),calls=[];
 await labDOM(async({document})=>{
  const host=document.querySelector('#lab-view'),status=document.querySelector('#lab-request-loading');
  host.hidden=true;assert.deepEqual(calls,['/api/model-api/catalog']);assert.equal(status.hidden,true);
  assert.match(document.querySelector('#lab-bench [name=robot]').textContent,/尚未读取/);
  assert.match(document.querySelector('#lab-jobs').textContent,/尚未读取/);
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-page=lab]').click();
  assert.equal(calls.length,5);assert.equal(status.hidden,false);assert.match(status.textContent,/目录/);
  assert.equal(document.querySelector('[data-lab-pane=bench]').getAttribute('aria-busy'),'true');assert.equal(host.hasAttribute('aria-busy'),false);assert.equal(status.querySelector('progress').hasAttribute('value'),false);
  assert.equal(host.hidden,true);
  release();await tick();await tick();
  assert.equal(calls.length,5);assert.equal(status.hidden,true);assert.equal(document.querySelector('[data-lab-pane=bench]').hasAttribute('aria-busy'),false);
  assert.match(document.querySelector('#lab-jobs').textContent,/暂无测评记录/);
  assert.match(document.querySelector('[name=dataset_id]').textContent,/尚未读取/);
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  assert.equal(calls.length,9);assert.equal(status.hidden,true);
 },async path=>{calls.push(path);await gate;return apiResponse(baseResponse(path));});
});

test('Lab local loading clears on read failure and abort, then accepts an explicit refresh',async()=>{
 for(const name of ['Error','AbortError']){
  let fail=true,calls=0;
  await labDOM(async({document})=>{
   document.querySelector('[data-page=lab]').click();await tick();
   assert.equal(document.querySelector('#lab-request-loading').hidden,true);
   assert.equal(document.querySelector('[data-lab-pane=bench]').hasAttribute('aria-busy'),false);
   assert.equal(document.querySelector('#lab-message').dataset.error,'true');
   assert.match(document.querySelector('#lab-message').textContent,name==='AbortError'?/已取消.*状态/:/fixture failure/);
   assert.equal(calls,4);
   assert.doesNotMatch(document.querySelector('#lab-method-list').textContent,/尚未读取/);
   assert.match(document.querySelector('#lab-method-list').textContent,/读取失败/);
   assert.doesNotMatch(document.querySelector('#lab-jobs').textContent,/尚未读取/);
   assert.match(document.querySelector('#lab-jobs').textContent,/读取失败/);
   assert.doesNotMatch(document.querySelector('#lab-bench [name=robot]').textContent,/尚未读取/);
   fail=false;
   document.querySelector('#lab-refresh').click();await tick();await tick();
   assert.equal(calls,8);assert.equal(document.querySelector('#lab-request-loading').hidden,true);
  },async path=>{
   if(path==='/api/model-api/catalog')return apiResponse({models:[],providers:[]});
   calls++;if(fail)throw Object.assign(Error('fixture failure'),{name});return apiResponse(baseResponse(path));
  });
 }
});

test('Lab form waits preserve mutation interlock and never automatically retry failed writes',async()=>{
 let release;const gate=new Promise(resolve=>release=resolve);let posts=0;
 await labDOM(async({document,Event})=>{
  const form=document.querySelector('#lab-import-runs');form.querySelector('[name=runs]').value='run-fixture';
  form.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));
  form.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));
  assert.equal(posts,1);assert.match(document.querySelector('#lab-request-loading').textContent,/等待服务返回/);
  release();await tick();assert.equal(posts,1);
  assert.equal(document.querySelector('#lab-request-loading').hidden,true);
  assert.match(document.querySelector('#lab-message').textContent,/write fixture failure/);
 },async(path,options)=>{assert.equal(options.method,'POST');posts++;await gate;throw Error('write fixture failure');});
});

test('Lab starts independent reads together and preserves partial success on timeout',async()=>{
 const calls=[];let rejectHistory;
 await labDOM(async({document})=>{
  document.querySelector('[data-page=lab]').click();await tick();
  assert.equal(calls.length,4);assert.equal(document.querySelectorAll('[name=tasks]').length,2);
  assert.equal(document.querySelectorAll('[name=method_ids]').length,1);
  rejectHistory(Object.assign(Error('signal timed out'),{name:'TimeoutError'}));await tick();await tick();
  assert.equal(calls.length,5,'history GET retries once on read timeout');
  rejectHistory(Object.assign(Error('signal timed out'),{name:'TimeoutError'}));await tick();await tick();
  assert.equal(document.querySelector('#lab-request-loading').hidden,true);
  assert.match(document.querySelector('#lab-message').textContent,/15 秒/);
  assert.match(document.querySelector('#lab-jobs').textContent,/读取失败/);
  assert.equal(document.querySelectorAll('[name=tasks]').length,2);
 },(path,options)=>{
  assert.notEqual(options.method,'POST');
  if(path==='/api/model-api/catalog')return Promise.resolve(apiResponse({models:[],providers:[]}));
  calls.push(path);if(isJobListPath(path))return new Promise((_,reject)=>rejectHistory=reject);
  return Promise.resolve(apiResponse(baseResponse(path)));
 });
});

test('Lab keeps only the latest pending tab read and never queues a write',async()=>{
 let release;const gate=new Promise(resolve=>release=resolve),calls=[];
 await labDOM(async({document,Event})=>{
  document.querySelector('[data-page=lab]').click();
  document.querySelector('[data-lab-tab=train]').click();document.querySelector('[data-lab-tab=references]').click();
  document.querySelector('#lab-capture').dispatchEvent(new Event('submit',{cancelable:true}));
  release();await tick();await tick();await tick();
  assert.equal(calls.filter(x=>x.endsWith('/references')).length,1);
  assert.equal(calls.filter(x=>isJobListPath(x)).length,1);
  assert.equal(document.querySelector('[data-lab-pane=references]').hidden,false);
  assert.equal(document.querySelector('#lab-request-loading').hidden,true);
 },async(path,options)=>{assert.notEqual(options.method,'POST');calls.push(path);await gate;return apiResponse(path.endsWith('/references')?{groups:[]}:baseResponse(path));});
});
test('public reference discovery failures stay outside the immutable reference table',async()=>{
 const references={schema_version:'tieract-public-references-v1',verified_at:'2026-11-13',
  discovery:{schema_version:'tieract-reference-discovery-v1',status:'ready',checked_at:'2026-11-13T12:00:00+00:00',sources:[
   {id:'robodojo-sim',benchmark:'RoboDojo',url:'https://example.invalid/robodojo',status:'changed',http_status:200,sha256:'a'.repeat(64),previous_sha256:'b'.repeat(64)},
   {id:'libero-openpi',benchmark:'LIBERO',url:'https://example.invalid/libero',status:'error',http_status:null,error:'fixture offline'}]},
  groups:[{benchmark:'RoboDojo',year:2026,track:'sim',version:'fixture',source:'https://example.invalid/source',verified_at:'2026-11-13',
   protocol:'fixture protocol',columns:['method','SR (%)'],rows:[{method:'Fixture Method','SR (%)':42.5}]}]};
 await labDOM(async({document})=>{
  document.querySelector('[data-page=lab]').click();await tick();await tick();
  document.querySelector('[data-lab-tab=references]').click();for(let i=0;i<4;i++)await tick();
  const discovery=document.querySelector('.lab-reference-discovery');
  assert.ok(discovery);assert.match(discovery.textContent,/来源有更新/);assert.match(discovery.textContent,/核对失败/);assert.match(discovery.textContent,/fixture offline/);
  assert.match(discovery.textContent,/不自动改写表格/);
  assert.match(document.querySelector('#lab-reference-list table').textContent,/Fixture Method/);
  assert.match(document.querySelector('#lab-reference-list table').textContent,/42\.5/);
 },async path=>apiResponse(path.endsWith('/references')?references:baseResponse(path)));
});


test('Lab request timeout identifies reads and preserves upstream status without retrying writes',()=>{
 const local=Object.assign(Error('signal timed out'),{name:'TimeoutError'});
 assert.match(labRequestError(local,'/api/lab/records/jobs').message,/作业列表读取超时.*15 秒/);
 assert.match(labRequestError(local,'/api/lab/records/jobs/job-x').message,/作业详情读取超时/);
 const upstream=Object.assign(Error('signal timed out'),{status:502});const wrapped=labRequestError(upstream,'/api/lab/evaluate',true);
 assert.equal(wrapped.status,502);assert.equal(wrapped.cause,upstream);assert.match(wrapped.message,/结果尚未确认.*勿重复提交/);
 const notFound=Object.assign(Error('missing'),{status:404});assert.equal(labRequestError(notFound,'/api/lab/methods/x'),notFound);
});


test('resume UI submits once and preserves the same selected job',async()=>{
 let job={id:'job-resume',kind:'evaluation',status:'cancelled',created_at:'2026-11-15T00:00:00Z',attempts:[{key:'s/one',status:'completed'},{key:'s/two',status:'cancelled'},{key:'s/three',status:'not_run'}]},calls=0,release;
 await labDOM(async({document})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();for(let i=0;i<4;i++)await tick();
  const button=document.querySelector('#lab-resume');assert.equal(button.hidden,false);assert.match(button.textContent,/继续测评 · 2 项/);
  assert.match(document.querySelector('#lab-resume-note').textContent,/保留 1 项/);
  button.click();button.click();await tick();assert.equal(calls,1);assert.equal(button.disabled,true);
  release();for(let i=0;i<4;i++)await tick();
  assert.equal(button.hidden,true);assert.equal(document.querySelectorAll('#lab-jobs [data-job-id]').length,1);
  assert.match(document.querySelector('#lab-resume-note').textContent,/第 1 次续测/);
 },async(path,options)=>{
  if(isJobListPath(path))return apiResponse([job]);
  if(cleanPath(path).endsWith('/records/jobs/job-resume'))return apiResponse(job);
  if(cleanPath(path).endsWith('/jobs/job-resume/resume')){calls++;await new Promise(resolve=>{release=resolve;});job={...job,status:'running',resume_count:1};return apiResponse(job);}
  return apiResponse(baseResponse(path));
 });
});

test('a late poll cannot replace a newly selected evaluation or its evidence tab',async()=>{
 const first={id:'job-old-poll',kind:'evaluation',status:'running',attempts:[],tasks:[]};
 const second={id:'job-current-view',kind:'evaluation',status:'completed',attempts:[],tasks:[]};
 let defer=false,release;
 await labDOM(async({document,Event,timers})=>{
  document.querySelector('[data-page=lab]').click();document.querySelector('[data-lab-tab=history]').click();for(let i=0;i<5;i++)await tick();
  document.querySelector('[data-job-id="job-old-poll"]').dispatchEvent(new Event('click'));for(let i=0;i<5;i++)await tick();
  defer=true;const polling=timers.at(-1)();await tick();assert.equal(typeof release,'function');
  document.querySelector('[data-job-id="job-current-view"]').dispatchEvent(new Event('click'));for(let i=0;i<5;i++)await tick();
  assert.equal(labJobFor(document).id,second.id);
  release(apiResponse(first));await polling;for(let i=0;i<5;i++)await tick();
  assert.equal(labJobFor(document).id,second.id);
 },async path=>{
  if(cleanPath(path).endsWith('/jobs/job-old-poll')&&defer)return new Promise(resolve=>{release=resolve;});
  return apiResponse(cleanPath(path).endsWith('/jobs/job-old-poll')?first:cleanPath(path).endsWith('/jobs/job-current-view')?second:isJobListPath(path)?[first,second]:baseResponse(path));
 });
});
