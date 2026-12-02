import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createLabMonitor} from '../src/lab_monitor.js';
import {labResponseTimes} from '../src/lab_job_state.js';
const job=()=>({id:'job',kind:'evaluation',status:'running',methods:{m:{recipe:{name:'方法一'}}},attempts:Array.from({length:18},(_,index)=>({name:`任务 ${index+1}`,method_id:'m',seed:42,run_id:`run-${index}`,status:index<9?'completed':index===9?'running':'not_run',evaluation_valid:index<9,success:index<9,phase:'thinking',round:5,elapsed_s:123}))});
function fixture(){const {document,window}=dom('<main><div id="lab-job-summary"></div></main>');return {document,window,view:createLabMonitor(document.querySelector('main'))};}

test('elapsed clocks advance between responses, survive stale polls and freeze at recorded completion',t=>{
 const {document,view}=fixture();
 let clock=0;
 t.mock.method(performance,'now',()=>clock);
 t.mock.timers.enable({apis:['setInterval']});
 const advance=ms=>{clock+=ms;t.mock.timers.tick(ms);};
 const start='2026-11-19T09:00:00Z';
 const a={status:'running',name:'装箱',method_id:'m',seed:42,phase:'thinking',round:1,started_at:start,elapsed_s:6};
 const data={id:'live',kind:'evaluation',status:'running',attempts:[a,{name:'后续任务',status:'not_run'}],updated_at:'2026-11-19T09:00:33Z'};
 const header=()=>view.root.querySelector('[data-monitor=current-state]').textContent;
 const duration=i=>view.root.querySelectorAll('tbody .monitor-elapsed')[i].textContent;
 try{
  labResponseTimes.set(data,{serverTime:Date.parse(start)+36000,receivedAt:clock});
  view.update(data);const row=view.root.querySelector('tbody tr');
  assert.match(header(),/已用 36 秒/);assert.equal(duration(0),'36 秒');assert.equal(duration(1),'—');
  advance(3000);assert.match(header(),/已用 39 秒/);assert.equal(duration(0),'39 秒');
  view.update({...data});assert.equal(duration(0),'39 秒');assert.equal(view.root.querySelector('tbody tr'),row);
  Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new document.defaultView.Event('visibilitychange'));
  advance(24000);assert.equal(duration(0),'39 秒');
  Object.defineProperty(document,'hidden',{configurable:true,value:false});document.dispatchEvent(new document.defaultView.Event('visibilitychange'));
  assert.equal(duration(0),'1 分 3 秒');assert.ok(header().endsWith(duration(0)));
  view.update({...data,status:'completed',attempts:[{...a,status:'completed',elapsed_s:62.8}]});
  advance(15000);assert.equal(duration(0),'1 分 2 秒');assert.doesNotMatch(header(),/已用/);
  view.update({id:'another',kind:'evaluation',status:'running',attempts:[{...a,started_at:undefined,elapsed_s:2.4}]});
  assert.equal(duration(0),'2 秒');advance(1000);assert.ok(header().endsWith('3 秒'));
  view.update({...data,id:'new-attempt',status:'queued',attempts:[{status:'queued'}]});
  assert.equal(duration(0),'—');advance(3000);assert.equal(duration(0),'—');
  view.update(null);assert.equal(view.root.hidden,true);
 }finally{view.destroy();}
});

test('first display uses the cached response age once and returning to progress catches up before the next tick',async t=>{
 const {document,view}=fixture();
 let now=1000;
 t.mock.method(performance,'now',()=>now);
 t.mock.timers.enable({apis:['setInterval']});
 const start=Date.parse('2026-11-19T09:00:00Z');
 const task={name:'装箱',status:'waiting_resource',started_at:new Date(start).toISOString(),elapsed_s:6};
 const job={id:'cached',kind:'evaluation',status:'running',attempts:[task]};
 const receipt={serverTime:start+36000,receivedAt:now};
 labResponseTimes.set(job,receipt);
 const header=()=>view.root.querySelector('[data-monitor=current-state] span').textContent;
 const row=()=>view.root.querySelector('tbody .monitor-elapsed').textContent;
 const check=expected=>{assert.equal(header(),expected);assert.equal(row(),expected);};
 try{
  now+=4200;
  view.update(job);check('40 秒');
  view.update(job);check('40 秒');
  const host=document.querySelector('main');
  host.hidden=true;
  await Promise.resolve();
  now+=11000;t.mock.timers.tick(11000);check('40 秒');
  host.hidden=false;
  await Promise.resolve();
  check('51 秒');
  view.tabs.set('analysis');
  await Promise.resolve();
  now+=4000;t.mock.timers.tick(4000);check('51 秒');
  view.tabs.set('progress');
  await Promise.resolve();
  check('55 秒');
  view.update({...job,status:'cancelled',attempts:[{...task,status:'cancelled',elapsed_s:53.1}]});
  now+=15000;t.mock.timers.tick(15000);assert.equal(row(),'53.1 秒');
 }finally{view.destroy();}
});

test('single-method tasks show shared context once; multi-method and multi-seed rows stay distinguishable',()=>{
 const {view}=fixture(),value=job();view.update(value);
 assert.equal(view.root.querySelector('[data-monitor=method-context]').textContent,'方法一');
 assert.equal(view.root.querySelector('tbody small').hidden,true);
 assert.equal(view.root.querySelector('tbody .monitor-seed').textContent,'种子 42');
 assert.equal(view.root.querySelector('tbody .monitor-phase').textContent,'','Ended task must not appear to still be reasoning');
 value.methods.n={recipe:{name:'方法二'}};value.attempts[0].method_id='n';value.attempts[0].seed=43;view.update(value);
 assert.equal(view.root.querySelector('[data-monitor=method-context]').textContent,'2 种方法');
 assert.equal(view.root.querySelector('tbody small').hidden,false);assert.equal(view.root.querySelector('tbody small').textContent,'方法二');
 assert.equal(view.root.querySelector('tbody .monitor-seed').textContent,'种子 43');view.destroy();
});

test('drawer polling preserves selection, page and DOM; a closed drawer does not reopen on polling',()=>{
 const {document,window,view}=fixture(),value=job();view.update(value);let chosen;
 document.addEventListener('tieract:inspect-attempt',e=>{chosen=e.detail.index;});
 view.root.querySelector('[data-page=next]').click();const row=view.root.querySelector('tbody tr');row.querySelector('button').click();
 const drawer=view.root.querySelector('.monitor-inspector');assert.equal(chosen,8);assert.equal(drawer.hidden,false);assert.equal(drawer.hasAttribute('open'),true);
 view.update({...value,attempts:value.attempts.map((a,i)=>({...a,round:i===9?6:a.round}))});
 // The page router reselects this tab whenever a live record arrives.
 view.tabs.buttons.get('progress').click();
 assert.equal(drawer.hidden,false);assert.equal(view.root.querySelector('tbody tr'),row);assert.equal(chosen,8);
 drawer.dispatchEvent(new window.Event('cancel',{cancelable:true}));
 assert.equal(drawer.hidden,true);assert.equal(drawer.hasAttribute('open'),false);assert.equal(row.querySelector('button').getAttribute('aria-expanded'),'false');
 view.update(value);view.tabs.buttons.get('progress').click();assert.equal(drawer.hidden,true);assert.equal(view.root.querySelector('tbody tr'),row);
 row.querySelector('button').click();view.tabs.buttons.get('evidence').click();assert.equal(drawer.hidden,true);view.destroy();
});

test('active task locator targets the real index and external timeline links retain that task',()=>{
 const {document,window,view}=fixture();view.update(job());let chosen;
 document.addEventListener('tieract:inspect-attempt',e=>{chosen=e.detail.index;});
 view.root.querySelector('[data-monitor=locate]').click();assert.equal(chosen,9);assert.equal(view.root.querySelector('tbody tr').dataset.index,'8');
 document.dispatchEvent(new window.CustomEvent('tieract:evidence-timeline',{detail:{jobId:'job',index:16}}));
 assert.equal(chosen,16);assert.equal(view.root.querySelector('tbody tr').dataset.index,'16');
 assert.equal(view.root.querySelector('.monitor-inspector h4').textContent,'任务 17');
 view.update({...job(),id:'new-job'});assert.equal(view.root.querySelector('.monitor-inspector').hidden,true);assert.equal(view.root.querySelector('tbody tr').dataset.index,'0');view.destroy();
});

test('empty search reset restores the full list and leaves controls usable',()=>{
 const {window,view}=fixture();view.update(job());const search=view.root.querySelector('input[type=search]');
 search.value='没有此任务';search.dispatchEvent(new window.Event('input'));
 assert.equal(view.root.querySelector('.monitor-empty').hidden,false);assert.equal(view.root.querySelectorAll('.monitor-task-table tbody tr').length,0);
 view.root.querySelector('[data-monitor=reset-filter]').click();assert.equal(search.value,'');assert.equal(view.root.querySelector('.monitor-empty').hidden,true);assert.equal(view.root.querySelectorAll('.monitor-task-table tbody tr').length,8);
 view.update({...job(),status:'cancelled',attempts:job().attempts.map(a=>({...a,status:'not_run'}))});
 assert.equal(view.root.querySelector('[data-monitor=locate]').hidden,true);assert.equal(view.root.querySelector('.monitor-current>.attempt-cost').hidden,true);view.destroy();
});

test('evidence deep links start in the evidence tab and round jumps keep that tab selected',()=>{
 const {document,window,view}=fixture(),prior=window.location;
 window.location={hash:'#/lab/job/job/evidence'};
 const value=job();
 try{
  view.update(value);
  assert.equal(view.tabs.buttons.get('evidence').getAttribute('aria-selected'),'true');
  let found;document.addEventListener('tieract:inspect-attempt',event=>{found=event.detail;});
  document.dispatchEvent(new window.CustomEvent('tieract:evidence-timeline',{detail:{jobId:'job',index:0,round:13,runId:'run-0'}}));
  assert.deepEqual(found,{index:0,scroll:false,round:13,runId:'run-0'});
  assert.equal(view.tabs.buttons.get('evidence').getAttribute('aria-selected'),'true');
  view.update({...value,status:'cancelled'});
  assert.equal(view.root.querySelector('.monitor-inspector').hidden,false);
 }finally{window.location=prior;view.destroy();}
});

test('destroy removes cross-component listeners so stale dialogs never reopen',()=>{
 const {document,window,view}=fixture();view.update(job());const drawer=view.root.querySelector('.monitor-inspector');view.root.querySelector('[data-inspect="0"]').click();view.destroy();
 document.dispatchEvent(new window.CustomEvent('tieract:open-attempt',{detail:{jobId:'job',index:1}}));
 assert.equal(drawer.hasAttribute('open'),false);assert.equal(drawer.hidden,true);
});

test('routing statistics stay available on demand without being duplicated by live updates',async()=>{
 const {document,view}=fixture();view.update(job());const slot=view.root.querySelector('.monitor-timeline-slot');
 const trace=document.createElement('div');trace.innerHTML='<div class="router-trace-summary">首次统计</div><section class="execution-trace">执行过程</section>';slot.append(trace);
 await new Promise(r=>setTimeout(r,0));const original=trace.querySelector('.router-trace-summary'),fold=trace.querySelector('details');
 assert.equal(fold.hasAttribute('open'),false);assert.equal(trace.firstElementChild.className,'execution-trace');assert.equal(fold.contains(original),true);
 fold.setAttribute('open','');original.textContent='刷新统计';await new Promise(r=>setTimeout(r,0));
 assert.equal(trace.querySelectorAll('details').length,1);assert.equal(fold.hasAttribute('open'),true);assert.equal(fold.contains(original),true);view.destroy();
});
