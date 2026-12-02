import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createLabTimeline,installLabTimeline,labTimelineAttempts} from '../src/lab_timeline.js';
import {labJobFor,publishLabJob} from '../src/lab_job_state.js';

const job=()=>({id:'test-job',methods:{m:{recipe:{name:'视觉方法',agent:{harness_mode:'autonomous'}}}},attempts:[
  {method_id:'m',task_id:'抓取',seed:42,run_id:'run-first',status:'completed',round:4},
  {method_id:'m',task_id:'摆放',seed:43,run_id:'run-live',status:'running',round:2,phase:'thinking'},
  {method_id:'m',task_id:'堆叠',seed:44,status:'not_run'}
]});
function fixture(){const {document,Event}=dom('<main></main>'),calls=[];const view=createLabTimeline(document.querySelector('main'),{renderTimeline:(_root,controller)=>calls.push(controller)});return {document,Event,calls,view};}

test('timeline labels identify task, method and seed without claiming missing run evidence',()=>{
  const rows=labTimelineAttempts(job());assert.match(rows[1].title,/摆放.*视觉方法.*43.*运行中/);assert.equal(rows[1].harness_mode,'autonomous');assert.equal(rows[2].run_id,undefined);
});
test('current live subtask is selected and feeds the existing workbench timeline',()=>{
  const f=fixture();f.view.update(job());assert.equal(f.view.panel.hidden,false);assert.equal(f.calls.at(-1).run_id,'run-live');assert.equal(f.calls.at(-1).active,true);assert.equal(f.calls.at(-1).round,2);f.view.destroy();
});
test('explicit selection remains pinned while the running subtask and progress change',()=>{
  const f=fixture(),row=job();f.view.update(row);f.view.choose(0);assert.equal(f.calls.at(-1).run_id,'run-first');assert.equal(f.calls.at(-1).active,false);
  row.attempts[1].round=7;f.view.update(row);assert.equal(f.calls.at(-1).run_id,'run-first');
  const follow=f.view.panel.querySelector('input');follow.checked=true;follow.dispatchEvent(new f.Event('change'));assert.equal(f.calls.at(-1).run_id,'run-live');assert.equal(f.calls.at(-1).round,7);f.view.destroy();
});
test('an unstarted or missing run clears the prior timeline and does not invent model calls',()=>{
  const f=fixture();f.view.update(job());f.view.choose(2);assert.equal(f.calls.at(-1).run_id,null);assert.match(f.view.panel.textContent,/此子任务尚未开始/);assert.equal(f.view.panel.querySelector('[data-timeline=records]').hidden,true);
  f.view.update({id:'training'});assert.equal(f.view.panel.hidden,true);f.view.destroy();
});
test('hidden page does not request timeline data and resumes on visibility',()=>{
  const f=fixture();f.document.querySelector('main').hidden=true;f.view.update(job());assert.equal(f.calls.length,0);
  f.document.querySelector('main').hidden=false;f.view.draw();assert.equal(f.calls.at(-1).run_id,'run-live');f.view.destroy();
});
test('switching jobs clears the old run even when both use the same subtask index',()=>{
  const f=fixture();f.view.update(job());const row=job();row.id='second-job';row.attempts[1].run_id='run-second';f.view.update(row);
  assert.equal(f.calls.at(-2).run_id,null);assert.equal(f.calls.at(-1).run_id,'run-second');f.view.destroy();
});
test('lab evidence updates drive the view and direct per-attempt links without changing lab records',async()=>{
  const {document}=dom('<section id="lab-view"><section data-lab-pane="history"><div id="lab-job-summary"></div><div id="lab-results"><section class="lab-attempt"></section><section class="lab-attempt"></section><section class="lab-attempt"></section></div></section></section>');
  const row=job(),calls=[];publishLabJob(document,row);
  const stop=installLabTimeline(document,{renderTimeline:(_root,c)=>calls.push(c)});
  assert.equal(document.querySelectorAll('[data-open-timeline]').length,2);assert.equal(calls.at(-1).run_id,'run-live');
  document.querySelector('[data-open-timeline="0"]').click();assert.equal(calls.at(-1).run_id,'run-first');
  assert.deepEqual(labJobFor(document),row);
  const updated=structuredClone(row);updated.attempts[1].round=9;publishLabJob(document,updated);assert.equal(calls.at(-1).run_id,'run-first');
  publishLabJob(document,null);assert.equal(document.getElementById('lab-execution-timeline').hidden,true);stop();
});
