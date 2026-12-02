import {test} from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createLabEvidenceView} from '../src/lab_evidence.js';
import {renderRoundTimeline,focusTimelineRound} from '../src/rounds.js';
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function waitFor(check){for(let i=0;i<100;i++){if(check())return;await delay(6);}assert.ok(check());}
const data={
 a:{finished:true,state:'executed',acknowledged:150,calls:[{state:'executed',acknowledged:150,round:13,receipt_round:313}]},
 b:{finished:true,state:'not_called',acknowledged:0,calls:[]},
 c:{finished:true,state:'inferred',acknowledged:0,calls:[{state:'inferred',acknowledged:0,round:489,receipt_round:489,reason:'stop'}]}
};
const job={id:'old',status:'completed',methods:{m:{recipe:{name:'混合控制'}}},
 tasks:[],attempts:['a','b','c'].map((id,i)=>({key:id,method_id:'m',name:['随机挂杯','随机推 T','挂杯'][i],status:'completed',run_id:id,seed:42}))};
test('per-execution badges distinguish simulation receipts, no call and reviewed zero; round links retain run and task identity',async()=>{
 const {document}=dom('<main></main>'),root=document.querySelector('main'),seen=[],batches=[];
 const ui=createLabEvidenceView(root,{loadActorEvidence:async ids=>{batches.push(ids);return {runs:data};},onTimeline:(...args)=>seen.push(args)});
 try{
  ui.update(job);
  await waitFor(()=>root.querySelector('.pi-inspect')?.textContent.includes('150'));
  assert.deepEqual(batches,[['a','b','c']]);
  assert.match(root.querySelector('[data-evidence-index="1"] .pi-inspect').textContent,/未调用/);
  assert.match(root.querySelector('[data-evidence-index="2"] .pi-inspect').textContent,/已推理但未执行.*已确认 0/);
  root.querySelector('.pi-inspect').click();
  const links=[...root.querySelectorAll('.pi-links button')];assert.equal(links.length,2);
  links.forEach(b=>b.click());assert.deepEqual(seen,[[0,'old',13,'a'],[0,'old',313,'a']]);
  ui.update(job);assert.equal(root.querySelector('.pi-links button'),links[0]);
 }finally{ui.destroy();}
});
test('late replies cannot populate another selected job',async()=>{
 const {document}=dom('<main></main>'),root=document.querySelector('main');let resolveFirst,calls=0;
 const ui=createLabEvidenceView(root,{loadActorEvidence:async()=>{if(++calls===1)return new Promise(resolve=>{resolveFirst=resolve;});return {runs:{b:data.b}};}});
 try{
  ui.update(job);await waitFor(()=>resolveFirst);
  ui.update({...job,id:'new',attempts:[job.attempts[1]]});
  await waitFor(()=>root.querySelector('.pi-inspect')?.textContent==='未调用');
  resolveFirst({runs:data});await delay(12);assert.equal(root.querySelectorAll('.pi-inspect').length,1);
  assert.equal(root.querySelector('.pi-inspect').textContent,'未调用');
 }finally{ui.destroy();}
});
test('archived receipts open the original run after a resumed task',async()=>{
 const {document,window}=dom('<main></main>'),root=document.querySelector('main'),seen=[];
 const latest={...job.attempts[1],previous_attempts:[{...job.attempts[0],status:'cancelled'}]};
 const ui=createLabEvidenceView(root,{loadActorEvidence:async()=>({runs:data}),onTimeline:(...args)=>seen.push(args)});
 try{
  ui.update({...job,attempts:[latest]});
  root.querySelector('[data-evidence-detail]').click();
  const history=root.querySelector('details[data-kind=previous]');
  history.setAttribute('open','');history.dispatchEvent(new window.Event('toggle'));
  await waitFor(()=>root.querySelector('[data-past-pi] .pi-links button'));
  root.querySelector('[data-past-pi] .pi-links button').click();
  assert.deepEqual(seen,[[0,'old',13,'a']]);
 }finally{ui.destroy();}
});
test('explicit round selects the actual paginated round, including after an asynchronous first load',async()=>{
 const {document}=dom('<main></main>'),root=document.querySelector('main');
 const ids=Array.from({length:42},(_,i)=>415-i*6);ids[35]=13;ids[17]=313;
 const original=globalThis.fetch;
 globalThis.fetch=async url=>{const offset=Number(new URL(url,'http://local').searchParams.get('offset')||0);return {ok:true,json:async()=>({total:ids.length,offset,round_numbers:ids,rounds:ids.slice(offset,offset+20).map(round=>({round,model_calls:[]})),session_calls:[]})};};
 try{
  renderRoundTimeline(root,{run_id:'a',active:false});focusTimelineRound(root,'a',13);
  await waitFor(()=>root.querySelector('[data-trace-target]')?.dataset.round==='13');
  focusTimelineRound(root,'a',313);await waitFor(()=>root.querySelector('[data-trace-target]')?.dataset.round==='313');
  assert.equal(root.querySelector('[data-trace-target]').hasAttribute('open'),true);
 }finally{globalThis.fetch=original;renderRoundTimeline(root,{run_id:null});}
});
