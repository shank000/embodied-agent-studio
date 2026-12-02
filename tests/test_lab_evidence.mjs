import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createLabEvidenceView,evidenceRows,evidenceStatus} from '../src/lab_evidence.js';
const fixture=()=>({id:'a',status:'completed',methods:{a:{recipe:{name:'方法甲'}},b:{recipe:{name:'方法乙'}}},
 tasks:[{method_id:'a',key:'s/t',task_id:'task',planned:2,executed:2,successes:0,valid_evaluations:0}],
 attempts:Array.from({length:19},(_,index)=>({method_id:index%2?'b':'a',key:'s/t',task_id:'task',seed:42+index,status:index===0?'failed':'timed_out',run_id:'run-'+index,elapsed_s:120,round:5,timing:{inference_calls:7,active_calls:1},error:index===0?'upstream error':null}))});
test('evidence filtering retains original attempt index across methods, seeds and states',()=>{
 const job=fixture();assert.equal(evidenceRows(job,'attempts',{query:'55'})[0].index,13);
 assert.deepEqual(evidenceRows(job,'attempts',{method:'b',status:'failed'}),[]);
 assert.deepEqual(evidenceRows(job,'attempts',{query:'方法乙'}).map(r=>r.index),[1,3,5,7,9,11,13,15,17]);
 assert.equal(evidenceStatus({status:'failed',limit_reached:'max_wall_time'}).key,'timed_out');
 assert.equal(evidenceStatus({status:'completed',success:true,evaluation_valid:false}).key,'unverified');
});
test('pagination, selected evidence and actions use the actual record, not the visible row number',()=>{
 const {document}=dom('<div id="host"></div>'),host=document.querySelector('#host'),seen=[];
 const ui=createLabEvidenceView(host,{onTimeline:index=>seen.push(['timeline',index]),onResult:id=>seen.push(['result',id])});ui.update(fixture());
 host.querySelector('[data-evidence-view=attempts]').click();host.querySelector('[data-evidence-page=next]').click();
 assert.equal(host.querySelector('tbody>tr').dataset.evidenceIndex,'8');
 host.querySelector('[data-evidence-detail="9"]').click();host.querySelector('[data-evidence-timeline]').click();host.querySelector('[data-evidence-result]').click();
 assert.deepEqual(seen,[['timeline',9],['result','run-9']]);
 assert.doesNotMatch(host.querySelector('.evidence-facts').textContent,/1 次进行中/);
 assert.match(host.querySelector('.evidence-facts').textContent,/已结束/);
 const row=host.querySelector('[data-evidence-index="9"]');ui.update(fixture());
 assert.equal(host.querySelector('[data-evidence-index="9"]'),row);assert.equal(host.querySelector('[data-evidence-detail="9"]').getAttribute('aria-expanded'),'true');
});
test('task drilldown matches the method, and read-only controls do not submit retests',()=>{
 const {document}=dom('<div id="host"></div>'),host=document.querySelector('#host');let retests=0;
 const ui=createLabEvidenceView(host,{onRetest:()=>retests++}),job=fixture();job.status='running';ui.update(job);
 assert.equal(host.querySelector('[data-evidence-retest]').disabled,true);
 host.querySelector('[data-evidence-retest]').click();assert.equal(retests,0);
 host.querySelector('[data-evidence-executions]').click();assert.equal(host.querySelector('[data-evidence-view=attempts]').getAttribute('aria-selected'),'true');
 assert.equal(host.querySelector('[data-evidence-index="1"]'),null);
 ui.update({...job,status:'completed'});host.querySelector('[data-evidence-view=tasks]').click();
 host.querySelector('[data-evidence-retest]').click();assert.equal(retests,1);
 ui.update(null);ui.update({...job,id:'another'});assert.equal(host.querySelector('[data-evidence-view=tasks]').getAttribute('aria-selected'),'true');
});
