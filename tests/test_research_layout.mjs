import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {dom} from './dom_fixture.mjs';
import {createLabMonitor,installLabMonitor,monitorStats,monitorAttempt} from '../src/lab_monitor.js';
import {installResultLayout} from '../src/result_layout.js';
import {installLabTimeline} from '../src/lab_timeline.js';
import {publishLabJob} from '../src/lab_job_state.js';
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
const job=()=>({id:'job-one',kind:'evaluation',status:'running',methods:{m:{recipe:{name:'方法一'}}},attempts:Array.from({length:25},(_,index)=>({name:`任务 ${index+1}`,method_id:'m',seed:42,run_id:`run-${index}`,status:index<10?'completed':index===10?'running':'not_run',evaluation_valid:index<10,success:index<5,round:3,elapsed_s:index<10?24:8}))});
function fixture(){return dom('<section id="lab-view"><section data-lab-pane="history"><div class="lab-columns lab-history"><aside class="lab-history-side"><div id="lab-live-panel" hidden><img id="lab-live-image"></div><div id="lab-jobs"></div></aside><div class="detail"><div class="lab-actions"><h3 id="lab-job-title">测评</h3><button id="lab-stop">停止</button></div><div id="lab-job-progress"></div><div id="lab-call-chart"></div><div id="lab-job-summary"></div><div id="lab-benchmark-chart"></div><div id="lab-results"></div><details><summary>完整证据</summary><pre id="lab-evidence"></pre></details></div></div></section></section>');}

test('monitor distinguishes pass, unsuccessful evaluation, runtime errors, time limits, and unknown evidence',()=>{
 const stats=monitorStats(job());assert.equal(stats.total,25);assert.equal(stats.done,10);assert.equal(stats.passed,5);assert.equal(stats.active,1);assert.equal(stats.pending,14);assert.equal(stats.attention,5);
 assert.equal(monitorAttempt({status:'completed',success:true,evaluation_valid:false}).passed,false);
 assert.equal(monitorAttempt({status:'failed',error:'单任务墙钟预算已耗尽。'}).label,'达到时限');
 assert.equal(monitorAttempt({status:'failed',error:'网络超时'}).label,'运行失败');
 assert.equal(monitorAttempt({status:'new-state'}).pending,false);
 assert.equal(monitorAttempt({status:'waiting_resource'}).active,true);
 assert.equal(monitorAttempt({status:'waiting_resource'}).label,'等待仿真资源');
});

test('monitor pages and filters tasks, preserves row identity through polling, and opens only requested task detail',t=>{
 const {document,Event}=fixture(),host=document.querySelector('.detail'),view=createLabMonitor(host);let inspected=null;document.addEventListener('tieract:inspect-attempt',event=>inspected=event.detail.index);
 t.after(()=>view.destroy());
 const value=job();view.update(value);
 assert.equal(document.querySelector('#lab-stop').closest('.lab-actions').nextElementSibling,view.root);
 assert.equal(view.root.querySelectorAll('.monitor-task-table tbody tr').length,8);
 const first=view.root.querySelector('tbody tr');view.update({...value,attempts:value.attempts.map((item,index)=>index===10?{...item,round:4}:item)});assert.equal(view.root.querySelector('tbody tr'),first);
 view.root.querySelector('[data-page=next]').click();assert.equal(view.root.querySelector('tbody tr').dataset.index,'8');
 view.root.querySelector('[data-filter=attention]').click();assert.equal(view.root.querySelectorAll('.monitor-task-table tbody tr').length,5);
 view.root.querySelector('tbody button').click();assert.equal(inspected,5);assert.equal(view.root.querySelector('.monitor-inspector').hidden,false);
 let opened=null;document.defaultView.addEventListener('embodiworks:open-result',event=>opened=event.detail.run_id);view.root.querySelector('[data-monitor=result]').click();assert.equal(opened,'run-5');
 view.root.querySelector('[data-monitor=locate]').click();assert.equal(inspected,10);assert.equal(view.root.querySelector('input[type=search]').value,'');
 const search=view.root.querySelector('input[type=search]');search.value='任务 25';search.dispatchEvent(new Event('input'));assert.equal(view.root.querySelectorAll('.monitor-task-table tbody tr').length,1);
 assert.equal(view.root.querySelector('tbody tr').dataset.index,'24');
 view.update({...value,id:'another'});assert.equal(search.value,'');assert.equal(view.root.querySelector('.monitor-inspector').hidden,true);
});

test('live monitor uses the existing evidence updates and original timeline rather than starting new jobs',async()=>{
 const {document}=fixture(),get=id=>document.getElementById(id);let draws=[];
 const stopTimeline=installLabTimeline(document,{renderTimeline:(root,state)=>draws.push(state)}),stopMonitor=installLabMonitor(document);
 const value=job();publishLabJob(document,value);await tick();await tick();
 assert.equal(document.querySelectorAll('#lab-monitor').length,1);assert.equal(document.querySelectorAll('#lab-execution-timeline').length,1);
 assert.ok(get('lab-execution-timeline').closest('.monitor-timeline-slot'));assert.ok(get('lab-results').closest('#monitor-panel-evidence'));
 document.querySelector('[data-monitor=locate]').click();assert.equal(draws.at(-1).run_id,'run-10');
 publishLabJob(document,{...value,attempts:value.attempts.map((item,index)=>index===10?{...item,round:8}:item)});await tick();
 assert.match(document.querySelector('[data-monitor=current-state]').textContent,/第 8 轮/);
 assert.equal(document.querySelectorAll('#lab-execution-timeline').length,1);stopMonitor();stopTimeline();
});

test('result hierarchy preserves controls and content, separates technical evidence, and resets tabs on record change',async()=>{
 const html=readFileSync(new URL('../index.html',import.meta.url),'utf8'),{document}=dom(html.match(/<body[^>]*>([\s\S]*?)<\/body>/i)[1]);
 const get=id=>document.getElementById(id),before=new Map([...document.querySelector('.log-detail-panel').querySelectorAll('[id]')].map(node=>[node.id,node]));
 get('log-detail-id').textContent='run-one';get('result-evaluation').hidden=false;get('result-evaluation-result').textContent='未通过环境验收';get('result-evaluation-evidence').innerHTML='<ul class="evaluation-failures"><li>目标未到达</li></ul>';
 const stop=installResultLayout(document);await tick();
 for(const [id,node] of before)assert.equal(get(id),node,id);
 assert.match(get('result-key-findings').textContent,/目标未到达/);
 assert.ok(get('result-round-timeline').closest('#result-detail-panel-execution'));
 assert.ok(get('result-cost-panel').closest('#result-detail-panel-usage'));
 assert.ok(get('log-detail').closest('#result-detail-panel-evidence'));
 get('result-detail-tab-execution').click();assert.equal(get('result-detail-panel-execution').hidden,false);assert.equal(get('result-detail-panel-overview').hidden,true);
 get('result-summary').innerHTML='<div>新的指标</div>';await tick();assert.equal(get('result-detail-panel-execution').hidden,false);
 get('log-detail-id').textContent='run-two';await tick();assert.equal(get('result-detail-panel-overview').hidden,false);
 get('log-detail-id').textContent='';await tick();assert.equal(document.querySelector('.result-layered').hidden,true);stop();
});
