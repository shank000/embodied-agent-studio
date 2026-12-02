import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {roundContent} from '../src/attempt_evidence.js';
import {createAttemptInspector} from '../src/attempt_inspector.js';

const round=(round,overrides={})=>({round,status:'complete',elapsed_s:4.5,events:[],calls:[],tools:[],...overrides});
const named=(round,overrides={})=>({round,status:'complete',elapsed_s:1,model_count:0,tool_count:0,models:[],tools:[],...overrides});
const time=n=>'2026-11-19T12:00:0'+n+'+00:00';
const evt=(event,n,data)=>({event,timestamp:time(n),data});
const tool=(name,request,receipt,key='tool:88:1')=>({key,name,request,receipt});
const settled=()=>new Promise(resolve=>setImmediate(resolve));
const init = ({data,request}={})=>{
  const {document}=dom();const root=document.querySelector('main'),queries=[];
  const view=createAttemptInspector(root,'run-1',{request:(id,q,signal)=>{
    assert.equal(id,'run-1');queries.push(q);
    return request ? request(q,signal) : Promise.resolve(data);
  }});
  return {root,view,queries};
};

test('model and executed tool records show real text, arguments, receipt, and named cameras',()=>{
  const html=roundContent(round(88,{
    calls:[{call_id:'m',model:'qwen-test',status:'complete',started_at:time(1),inference_s:2,input_tokens:814,
      output_tokens:65,reasoning:{availability:'returned',source:'provider_public_summary',text:'Check both grippers.'},
      public_text:'<standby> Ready.',public_tool_calls:[{name:'actor_act',arguments:{instruction:'proposed move'}}]}],
    tools:[tool('actor_act',evt('tool_call',4,{arguments:{instruction:'carry the green bowl',
      active_groups:['left'],actions_per_chunk:25,max_chunks:6}}),evt('tool_result',5,{result:{status:'queued',message:'Waiting for the actor.'}}))],
    events:[evt('observation',0,{observation:{task_instruction:'Stack everything.',cameras:[{name:'主视角',image_ref:'observations/88-before.jpg'},{name:'Unsafe',image_ref:'../test.png'}]}}),
      evt('observation_after',6,{observation:{cameras:[{name:'主视角',image_ref:'observations/88-after.jpg'}]}})],
    after:{evaluation_valid:true,success:false,evaluation:{score:0}},
  }),{runId:'safe-run'});
  assert.match(html,/Check both grippers\./);
  assert.match(html,/&lt;standby&gt; Ready\./);
  assert.match(html,/模型提出的工具请求/);
  assert.match(html,/carry the green bowl/);
  assert.match(html,/参与的机械臂|每段动作数/);
  assert.match(html,/Waiting for the actor\./);
  assert.match(html,/已排队/);
  assert.match(html,/环境尚未通过/);
  assert.match(html,/observations\/88-before.jpg/);
  assert.match(html,/observations\/88-after.jpg/);
  assert.doesNotMatch(html,/test\.png|<standby>/);
  assert.ok(html.indexOf('data-kind="model"')<html.indexOf('data-kind="tool"'));
});

test('missing inputs, orphan receipts and unverified historical verdicts are labeled from evidence',()=>{
  const html=roundContent(round(88,{status:'verified',tools:[
    tool('actor_act',null,evt('tool_result',3,{result:{message:'receipt alone'}})),
    tool('arm_step',evt('tool_call',5,{arguments:{arms:[]}}),null,'tool:88:2'),
  ]}),{runId:'run-1'});
  assert.match(html,/验收证据待确认/);
  assert.doesNotMatch(html,/环境验收通过/);
  assert.match(html,/本轮没有保存独立的模型请求/);
  assert.match(html,/未保存与此回执对应的请求/);
  assert.match(html,/这条记录只保存了工具请求/);
  assert.match(html,/1 次调用 · 1 条独立回执/);
});

test('overview opens the saved model round, and selecting a number loads exactly that round',async()=>{
  const indexed=[named(301,{tool_count:1,tools:['observe']}),named(164,{models:['fixture'],model_count:1}),named(14)];
  const records=new Map([[164,round(164,{calls:[{call_id:'first',status:'complete',model:'fixture',public_text:'Action returned'}]})],[301,round(301,{tools:[tool('observe',evt('tool_call',3,{arguments:{}}),evt('tool_result',4,{result:'camera saved'}),'tool:301:1')]})]]);
  const f=init({request:async q=>({index:indexed,round:records.get(q.round??164),active:false})});
  f.view.update({active:false,status:'completed'});
  await settled();
  assert.match(f.root.querySelector('.attempt-round-heading').textContent,/164/);
  assert.match(f.root.textContent,/Action returned/);
  f.view.focus(301);
  await settled();
  assert.equal(f.queries.at(-1).round,301);
  assert.match(f.root.textContent,/camera saved/);
  assert.match(f.root.textContent,/本轮没有保存独立的模型请求/);
  const filters=f.root.querySelectorAll('.attempt-filters button');
  filters[1].click();
  assert.match(f.root.querySelector('.attempt-round-heading').textContent,/164/);
  assert.equal(f.root.querySelectorAll('.attempt-round-list li').length,1);
  f.view.destroy();
});

test('trace opens the exact call and a stale response cannot replace the selected round',async()=>{
  const index=[named(7,{tools:['observe'],tool_count:1}),named(3,{models:['fixture'],model_count:1}),named(1,{model_count:1})];
  const span={id:'selected-model',call_id:'selected-model',round:3,label:'fixture',lane:'model',model:'fixture',start_s:3,end_s:8,duration_s:5,status:'complete'};
  let finishOld;
  const f=init({request:q=>{
    if(q.view==='trace')return Promise.resolve({execution_trace:{duration_s:9,spans:[span]},active:false});
    if(q.round===1)return new Promise(resolve=>{finishOld=()=>resolve({round:round(1),active:false});});
    return Promise.resolve({index,active:false,round:q.round===3?round(3,{calls:[{call_id:span.call_id,model:'fixture',public_text:'precise record',status:'complete'}]}):round(7)});
  }});
  f.view.update({active:false,status:'completed'});await settled();
  f.view.focus(1);
  f.root.querySelector('#attempt-inspection-tab-trace').click();
  await settled();
  f.root.querySelector('[data-call-span=selected-model]').click();
  await settled();
  finishOld();await settled();
  assert.equal(f.root.querySelector('#attempt-inspection-tab-round').getAttribute('aria-selected'),'true');
  assert.match(f.root.querySelector('.attempt-round-heading').textContent,/第 3 轮/);
  assert.equal(f.root.querySelector('[data-highlight=true]').dataset.focusKey,'selected-model');
  assert.match(f.root.textContent,/precise record/);
  f.view.destroy();
});

