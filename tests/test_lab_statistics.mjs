import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {labStatistics,statisticsCost,statisticsDuration,createLabStatistics} from '../src/lab_statistics.js';
import {createLabMonitor} from '../src/lab_monitor.js';
import {publishLabCosts} from '../src/lab_costs.js';

const attempt=(method,task,seed,extra={})=>({method_id:method,key:task,name:task,seed,status:'completed',evaluation_valid:true,success:true,elapsed_s:20,...extra});
const job=rows=>({id:'job',kind:'evaluation',status:'running',spec:{backend:'robodojo'},methods:{a:{recipe:{name:'同名配置'}},b:{recipe:{name:'同名配置'}}},attempts:rows,aggregate:{}});
function fixture(){const {document,window}=dom('<main><div id="analysis"><div id="lab-job-summary">汇总</div><div id="lab-benchmark-chart">图表</div><div id="lab-call-chart"><button>原有图表控制</button></div></div></main>');const host=document.querySelector('#analysis');return {document,window,host,view:createLabStatistics(host)};}

test('zero success is distinct from missing acceptance and native scores without boolean outcomes',()=>{
 const rows=[attempt('a','one',42,{success:false}),attempt('a','two',42,{success:null}),attempt('b','one',42,{status:'timed_out',evaluation_valid:false,success:false}),attempt('b','two',42,{status:'not_run',evaluation_valid:false,success:null})];
 const model=labStatistics(job(rows));assert.equal(model.valid,1);assert.equal(model.rate,0);assert.equal(model.methods[0].rate,0);assert.equal(model.methods[1].rate,null);assert.equal(model.methods[1].meanTime,null);assert.equal(model.finalRate,null);
});

test('pairing compares identical tasks, seeds and repeat positions, not method names or unequal plans',()=>{
 const rows=[attempt('a','x',42),attempt('a','x',42,{success:false}),attempt('a','x',43),attempt('b','x',42,{success:false}),attempt('b','x',42,{evaluation_valid:false}),attempt('b','y',43)];
 const model=labStatistics(job(rows));assert.equal(model.methods.length,2);assert.equal(model.samePlan,false);assert.equal(model.shared,1);assert.equal(model.methods[0].common.rate,1);assert.equal(model.methods[1].common.rate,0);assert.equal(model.methods[0].rate,2/3);
 const repeated=labStatistics(job([attempt('a','x',42),attempt('a','x',42),attempt('b','x',42),attempt('b','x',42)]));assert.equal(repeated.shared,2);assert.equal(repeated.samePlan,true);
 const unidentified=labStatistics(job([attempt('a',null,42),attempt('b',null,42)]));assert.equal(unidentified.shared,0);assert.equal(unidentified.samePlan,false);
});

test('average elapsed uses only accepted timed samples and never guesses missing durations',()=>{
 const model=labStatistics(job([attempt('a','x',42),attempt('a','y',42,{success:false,elapsed_s:40}),attempt('a','z',42,{elapsed_s:null}),attempt('a','timeout',42,{evaluation_valid:false,elapsed_s:3600})]));
 assert.equal(model.methods[0].meanTime,30);assert.equal(model.methods[0].timed,2);assert.equal(model.valid,3);assert.equal(statisticsDuration(null),'—');assert.equal(statisticsDuration(0),'0.0 秒');assert.equal(statisticsDuration(3661),'1 小时 1 分');
});

test('billing counts archived executions once, retains saved complete totals and distinguishes zero from unknown',()=>{
 const archived={run_id:'old',status:'completed',cost:{status:'complete',amount_usd:2}};
 const rows=[attempt('a','x',42,{run_id:'now',cost:{status:'complete',amount_usd:3},previous_attempts:[archived]}),attempt('a','duplicate',42,{run_id:'old',cost:{status:'complete',amount_usd:2}}),attempt('a','free',42,{run_id:'free',cost:{status:'complete',amount_usd:0}}),attempt('a','pending',42,{status:'not_run',evaluation_valid:false})];
 assert.deepEqual(statisticsCost(rows,{runs:{now:{summary:{priced:1,amount:0.5,missing:3}}}}),{amount:5,known:3,incomplete:0,reference:0});
 assert.equal(statisticsCost([rows[2]]).amount,0);assert.equal(statisticsCost([attempt('a','unknown',42)]).amount,null);
 const ref=statisticsCost([attempt('a','sub',42,{run_id:'r'})],{runs:{r:{summary:{priced:0,amount:0,referenceCalls:3,referenceAmount:4}}}});assert.equal(ref.amount,null);assert.equal(ref.reference,1);
});

test('live billing belongs to its job and incomplete costs are explicit',()=>{
 const value=job([attempt('a','x',42,{run_id:'r'})]);
 const other={jobId:'other',runs:{r:{summary:{priced:1,amount:4}}}};assert.equal(labStatistics(value,other).cost.amount,null);
 const live={...other,jobId:'job',runs:{r:{summary:{priced:1,amount:4,missing:2}}}};assert.equal(labStatistics(value,live).cost.amount,4);assert.equal(labStatistics(value,live).cost.incomplete,1);
 value.aggregate={cost_known_usd:0,cost_known_attempts:1,cost_unknown_attempts:0};assert.equal(labStatistics(value).cost.amount,0);
});

test('method detail pages preserve original indices, filters, row identity and selection while polling',()=>{
 const {document,window,view}=fixture(),rows=Array.from({length:20},(_,i)=>attempt(i%2?'b':'a','task '+i,42,{run_id:'r'+i})),value=job(rows);view.update(value);
 const methodButtons=view.root.querySelectorAll('.statistics-method-table button');methodButtons[1].click();const dialog=view.root.querySelector('dialog');assert.equal(dialog.hidden,false);assert.equal(methodButtons[1].getAttribute('aria-expanded'),'true');
 view.root.querySelector('[data-stats=detail-next]').click();let first=dialog.querySelector('tbody tr');assert.equal(first.dataset.attempt,'17');
 view.update({...value,attempts:value.attempts.map(a=>({...a,elapsed_s:30}))});assert.equal(dialog.querySelector('tbody tr'),first);assert.equal(dialog.hidden,false);assert.equal(first.querySelector('.statistics-time').textContent,'30.0 秒');
 let target;document.addEventListener('tieract:evidence-timeline',e=>{target=e.detail;});first.querySelector('[data-statistics-timeline]').click();assert.deepEqual(target,{jobId:'job',index:17});assert.equal(dialog.hidden,true);
 methodButtons[0].click();const input=dialog.querySelector('input');input.value='task 8';input.dispatchEvent(new window.Event('input'));view.update(value);assert.equal(dialog.querySelectorAll('tbody tr').length,1);assert.equal(dialog.querySelector('tbody tr').dataset.attempt,'8');
 let result;window.addEventListener('embodiworks:open-result',e=>{result=e.detail;});dialog.querySelector('[data-statistics-result]').click();assert.deepEqual(result,{run_id:'r8'});view.update(value);assert.equal(dialog.hidden,true);view.destroy();
});

test('common-sample selection, currency updates and expandable originals survive updates without replacement',()=>{
 const {document,window,view}=fixture(),value=job([attempt('a','x',42,{run_id:'r'}),attempt('a','y',42),attempt('b','x',42,{success:false})]);view.update(value);
 const original=document.querySelector('#lab-call-chart'),select=view.root.querySelector('.statistics-scope select');select.value='common';select.dispatchEvent(new window.Event('change'));assert.match(view.root.querySelector('[data-stats=comparison-note]').textContent,/1 组共同/);
 assert.equal(view.root.querySelector('[data-stats=usage]'),null);assert.equal(original.closest('dialog'),null);
 assert.equal(view.root.querySelector('.statistics-usage-slot').firstElementChild,original);
 publishLabCosts(document,{jobId:'job',runs:{r:{summary:{priced:1,amount:0.2}}}});assert.equal(view.root.querySelector('[data-stats=cost]').dataset.currencyAmount,'0.2');assert.equal(view.root.querySelector('dialog').hidden,true);assert.equal(document.querySelector('#lab-call-chart'),original);
 view.update(value);assert.equal(select.value,'common');view.root.querySelector('dialog').dispatchEvent(new window.Event('cancel',{cancelable:true}));view.update(value);assert.equal(view.root.querySelector('dialog').hidden,true);
 view.update({...value,id:'new'});assert.equal(select.value,'all');view.update({...value,id:'training',kind:'training'});assert.equal(view.root.hidden,true);assert.equal(original.parentElement.id,'analysis');view.destroy();
});

test('monitor integration keeps task drawers and statistics drawers independent, with timeline cross-navigation',()=>{
 const {document,window}=dom('<main><div id="lab-job-summary"></div><div id="lab-call-chart"></div></main>'),view=createLabMonitor(document.querySelector('main')),value=job([attempt('a','x',42,{run_id:'r'})]);view.update(value);
 const progress=view.root.querySelector('.monitor-inspector'),statistics=view.root.querySelector('.statistics-dialog');view.tabs.buttons.get('analysis').click();view.root.querySelector('.statistics-method-table button').click();
 view.update(value);view.tabs.buttons.get('analysis').click();assert.equal(statistics.hidden,false);assert.equal(progress.hidden,true);
 let index;document.addEventListener('tieract:inspect-attempt',e=>{index=e.detail.index;});statistics.querySelector('[data-statistics-timeline]').click();assert.equal(index,0);assert.equal(statistics.hidden,true);assert.equal(progress.hidden,false);assert.equal(view.tabs.buttons.get('progress').getAttribute('aria-selected'),'true');
 progress.dispatchEvent(new window.Event('cancel',{cancelable:true}));view.tabs.buttons.get('analysis').click();view.root.querySelector('[data-stats=definitions]').click();view.tabs.buttons.get('evidence').click();assert.equal(statistics.hidden,true);view.destroy();
});

test('method pagination and empty result filters do not drop records or invent zero rates',()=>{
 const {window,view}=fixture(),value=job(Array.from({length:9},(_,i)=>attempt('m'+i,'task'+i,42,{status:'not_run',evaluation_valid:false,success:null})));view.update(value);assert.equal(view.root.querySelectorAll('.statistics-method-table tbody tr').length,6);assert.equal(view.root.querySelector('.statistics-rate strong').textContent,'—');
 view.root.querySelector('[data-stats=next]').click();assert.equal(view.root.querySelectorAll('.statistics-method-table tbody tr').length,3);view.root.querySelector('.statistics-method-table button').click();const select=view.root.querySelector('.statistics-detail-toolbar select');select.value='passed';select.dispatchEvent(new window.Event('change'));assert.equal(view.root.querySelector('[data-stats=detail-empty]').hidden,false);assert.equal(view.root.querySelector('[data-stats=detail-range]').textContent,'0 项');view.destroy();
});
