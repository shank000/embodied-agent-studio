import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {renderExecutionTrace,traceMarkup} from '../src/execution_trace.js';
import {traceModels} from '../src/trace_models.js';
import {renderRoundTimeline} from '../src/rounds.js';
import {callOutputState} from '../src/call_output.js';

const span=(id,model,start,end,round=1)=>({id,call_id:id,lane:'model',model,label:model,start_s:start,end_s:end,duration_s:end-start,round,status:'complete'});
const settle=async()=>{await new Promise(r=>setImmediate(r));await new Promise(r=>setImmediate(r));};

test('each model has one named group, and concurrent same-model requests remain distinct',()=>{
  const {document}=dom(),root=document.querySelector('main');
  const spans=[span('q1','qwen',0,50),span('d1','deepseek',10,30),span('q2','qwen',12,20),span('q3','qwen',51,55)];
  root.innerHTML=traceMarkup({duration_s:100,spans});
  const groups=[...root.querySelectorAll('.trace-lane')];
  assert.deepEqual(groups.map(g=>g.dataset.model),['qwen','deepseek']);
  assert.equal(groups[0].querySelectorAll('.trace-track').length,2);
  assert.equal(groups[0].querySelectorAll('[data-span]').length,3);
  assert.equal(root.querySelectorAll('[data-span]').length,4);
  assert.doesNotMatch(root.textContent,/模型请求 2/);
  const models=traceModels(spans);
  root.innerHTML=traceMarkup({duration_s:100,view_start_s:40,view_end_s:55,spans:[spans[0],spans[3]],model_rows:models});
  assert.deepEqual([...root.querySelectorAll('[data-model]')].map(g=>g.dataset.model),['qwen','deepseek']);
  assert.equal(root.querySelector('[data-model=deepseek]').dataset.modelTone,'1');
  assert.match(root.querySelector('[data-model=deepseek]').textContent,/暂无请求/);
});

test('hover and focus inspect; activation alone navigates to the selected request',()=>{
  const {document}=dom(),root=document.querySelector('main'),activated=[];
  const s=span('first','qwen',1,4);
  renderExecutionTrace(root,{execution_trace:{duration_s:8,spans:[s]}},{onActivate:s=>activated.push(s.call_id)});
  const block=root.querySelector('[data-span]');block.onpointerenter();block.onfocus();assert.equal(activated.length,0);
  block.click();assert.deepEqual(activated,['first']);
  root.querySelector('[data-call-span]').click();assert.deepEqual(activated,['first','first']);
});

test('click opens the correct request across nonconsecutive round pages and polling never repeats the scroll',async()=>{
  const {document,window}=dom(),root=document.querySelector('main'),original=globalThis.fetch,requests=[],scrolled=[];
  window.HTMLElement.prototype.scrollIntoView=function(){scrolled.push(this);};
  const numbers=Array.from({length:22},(_,i)=>(22-i)*3),target=span('old-call','qwen',0,2,3);
  globalThis.fetch=async url=>{requests.push(url);const offset=Number(new URL(url,'http://local').searchParams.get('offset'));
    return {ok:true,json:async()=>({total:22,round_numbers:numbers,rounds:numbers.slice(offset,offset+20).map(round=>({round,status:'complete',calls:round===3?[{call_id:'old-call',model:'qwen',public_text:'precise saved output',status:'complete'}]:[]})),execution_trace:{duration_s:5,spans:[target]}})};};
  try{
    renderRoundTimeline(root,{run_id:'pages',status:'running',active:true});await settle();
    root.querySelector('[data-span=old-call]').click();await settle();
    assert.match(requests[1],/offset=20$/);
    const card=root.querySelector('[data-round="3"]'),call=card.querySelector('[data-call-id=old-call]');
    assert.equal(card.open,true);assert.equal(call.dataset.traceTarget,'true');assert.deepEqual(scrolled,[call]);
    renderRoundTimeline(root,{run_id:'pages',status:'complete',active:false});await settle();
    assert.equal(scrolled.length,1);assert.equal(root.querySelector('[data-round="3"]').open,true);
  }finally{globalThis.fetch=original;}
});

test('preparation request clicks open the exact call without fabricating a round',async()=>{
  const {document,window}=dom(),root=document.querySelector('main'),original=globalThis.fetch,scrolled=[];
  window.HTMLElement.prototype.scrollIntoView=function(){scrolled.push(this);};
  globalThis.fetch=async()=>({ok:true,json:async()=>({total:0,rounds:[],preparation_calls:[{call_id:'prep',round:0,public_text:'saved',status:'complete'}],execution_trace:{duration_s:1,spans:[span('prep','qwen',0,1,0)]}})});
  try{renderRoundTimeline(root,{run_id:'prep-run',active:false});await settle();root.querySelector('[data-span=prep]').click();await settle();
    assert.equal(root.querySelector('details[data-call=prep]').open,true);assert.equal(scrolled[0].dataset.callId,'prep');assert.equal(root.querySelector('[data-round="0"]'),null);
  }finally{globalThis.fetch=original;}
});

test('old uncollected records and real tool-only responses have different empty states',()=>{
  const legacy=callOutputState({upstream_protocol:'chat_completions',status:'complete'},{ended:true});
  assert.match(legacy.publicMissing,/历史请求未保存/);
  const tools=callOutputState({output_capture:{status:'captured'},status:'complete',public_tool_calls:[{name:'move'}]},{ended:true});
  assert.match(tools.publicMissing,/发起了工具请求/);assert.equal(tools.legacy,false);
  const returned=callOutputState({upstream_protocol:'responses',public_text:'real',reasoning:{availability:'returned',source:'provider_public_summary',text:'returned summary'}},{ended:true});
  assert.equal(returned.legacy,false);assert.equal(returned.reasoning,'returned summary');
});
