import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {traceMarkup,renderExecutionTrace} from '../src/execution_trace.js';
import {applyTraceGeometry,installTraceLayout} from '../src/trace_layout.js';

test('100-round traces retain distinct time positions without CSP-blocked inline markup',()=>{
 const {document}=dom(),root=document.querySelector('main');
 const spans=Array.from({length:100},(_,i)=>({id:`model-${i}`,lane:'model',round:i+1,label:'qwen3.8-flash',start_s:i*14.2,end_s:i*14.2+10,duration_s:10,status:'complete'}));
 spans.push({id:'late-action',lane:'environment',round:100,label:'动作执行与核验',start_s:1422.04,end_s:1423.25,duration_s:1.21,status:'complete'});
 const trace={duration_s:1424.93,phase_timing_available:true,spans};
 assert.doesNotMatch(traceMarkup(trace),/style=/);
 renderExecutionTrace(root,{execution_trace:trace});
 const buttons=[...root.querySelectorAll('.trace-model')];
 assert.equal(buttons.length,100);assert.equal(new Set(buttons.map(button=>button.style.left)).size,100);
 const last=root.querySelector('[data-span=late-action]');assert.ok(parseFloat(last.style.left)>99.7);assert.ok(parseFloat(last.style.width)<1);
 last.onpointerenter();assert.match(root.querySelector('.trace-detail').textContent,/1422\.04.*1423\.25/);
 root.querySelector('.trace-round').value='100';root.querySelector('.trace-round').onchange();
 assert.equal(root.querySelectorAll('.trace-block').length,2);assert.equal(root.querySelector('.trace-model').style.left,'0%');
 assert.equal(root.querySelector('[data-span=late-action]').getAttribute('aria-pressed'),'true');
 renderExecutionTrace(root,{execution_trace:trace});assert.equal(root.querySelector('.trace-round').value,'100');
});

test('legacy production renderers get CSSOM positions on initial load and live replacement',async()=>{
 const {document}=dom('<main><div class="trace-chart"><button class="trace-block" style="left:91.25%;width:.5%">late</button></div></main>');
 const stop=installTraceLayout(document),first=document.querySelector('button');
 assert.equal(first.style.left,'91.25%');assert.equal(first.style.width,'0.5%');
 document.querySelector('.trace-chart').innerHTML='<button class="trace-block" style="left:25%;width:3%">updated</button>';
 await new Promise(resolve=>setTimeout(resolve,0));
 assert.equal(document.querySelector('button').style.left,'25%');assert.equal(document.querySelector('button').style.width,'3%');stop();
});

test('out-of-range or invalid geometry cannot create overflow or injected styles',()=>{
 const {document}=dom('<main><button class="trace-block" data-trace-left="99.99" data-trace-width="30"></button><button class="trace-block" data-trace-left="NaN" data-trace-width="4"></button></main>');
 applyTraceGeometry(document);
 const [clipped,invalid]=document.querySelectorAll('button');
 assert.ok(parseFloat(clipped.style.left)+parseFloat(clipped.style.width)<=100.0001);
 assert.equal(invalid.hasAttribute('style'),false);
});

test('live trace refresh preserves keyboard focus without pulling the reading position back',()=>{
 const {document,window}=dom('<main></main><input id="outside">'),root=document.querySelector('main');
 let active=null,scrollTop=1200;const focused=[];
 Object.defineProperty(document,'activeElement',{configurable:true,get:()=>active});
 window.HTMLElement.prototype.focus=function(options){active=this;focused.push({node:this,options});if(!options?.preventScroll)scrollTop=200;this.onfocus?.();};
 const span={id:'selected-action',lane:'tool',round:1,label:'execute_action',start_s:10,end_s:12,duration_s:2,status:'running'};
 const data=elapsed=>({execution_trace:{duration_s:elapsed,spans:[{...span,end_s:elapsed,duration_s:elapsed-10}]}});
 renderExecutionTrace(root,data(12));
 root.querySelector('[data-trace-view=time]').click();
 root.querySelector('[data-span]').focus();scrollTop=1200;focused.length=0;
 for(const elapsed of [13,14,15]){
  renderExecutionTrace(root,data(elapsed));
  assert.equal(scrollTop,1200);
  assert.equal(active,root.querySelector('[data-span]'));
  assert.equal(active.getAttribute('aria-pressed'),'true');
 }
 assert.equal(focused.length,3);assert.ok(focused.every(call=>call.options?.preventScroll===true));
 active=document.getElementById('outside');focused.length=0;
 renderExecutionTrace(root,data(16));
 assert.equal(active,document.getElementById('outside'));assert.equal(focused.length,0);assert.equal(scrollTop,1200);
});

test('refreshing another trace cannot steal focus when both charts use the same span identifiers',()=>{
 const {document,window}=dom('<main id="first"></main><main id="second"></main>');
 let active=null;const focused=[];
 Object.defineProperty(document,'activeElement',{configurable:true,get:()=>active});
 window.HTMLElement.prototype.focus=function(options){active=this;focused.push({node:this,options});this.onfocus?.();};
 const data={execution_trace:{duration_s:2,spans:[{id:'model-1',lane:'model',round:1,label:'模型请求',start_s:0,end_s:2,duration_s:2,status:'complete'}]}};
 const first=document.getElementById('first'),second=document.getElementById('second');
 renderExecutionTrace(first,data);renderExecutionTrace(second,data);
 first.querySelector('[data-trace-view=time]').click();second.querySelector('[data-trace-view=time]').click();
 const button=first.querySelector('[data-span]');button.focus();focused.length=0;
 renderExecutionTrace(second,data);
 assert.equal(active,button);assert.equal(focused.length,0);
});

test('millisecond tools keep full names beside long model calls without distorting the time overview',()=>{
 const {document}=dom(),root=document.querySelector('main');
 const data={execution_trace:{duration_s:801,spans:[
  {id:'long-model',lane:'model',round:1,label:'qwen3.8-flash',start_s:0,end_s:800,duration_s:800,status:'complete'},
  {id:'short-tool',lane:'tool',round:1,label:'execute_action_with_collision_check',start_s:800,end_s:800.005,duration_s:.005,status:'complete'}]}};
 const original=JSON.stringify(data);renderExecutionTrace(root,data);
 assert.equal(root.querySelector('.trace-chart').hidden,true);assert.equal(root.querySelector('.trace-calls').hidden,false);
 assert.equal(root.querySelectorAll('.trace-call-row').length,2);
 const tool=root.querySelector('[data-call-span=short-tool]');
 assert.equal(tool.querySelector('.trace-call-name>strong').textContent,'execute_action_with_collision_check');
 assert.equal(tool.querySelector('.trace-call-timing>strong').textContent,'5 ms');
 assert.equal(tool.hasAttribute('style'),false,'row size is not proportional to duration');
 tool.click();assert.equal(tool.getAttribute('aria-pressed'),'true');
 root.querySelector('[data-trace-lane=tool]').click();assert.equal(root.querySelectorAll('.trace-call-row').length,1);
 root.querySelector('[data-trace-view=time]').click();assert.equal(root.querySelector('.trace-chart').hidden,false);
 assert.ok(parseFloat(root.querySelector('[data-span=long-model]').style.width)>99);
 assert.ok(parseFloat(root.querySelector('[data-span=short-tool]').style.width)<1);
 assert.equal(JSON.stringify(data),original,'presentation does not change measured durations');
});

test('call filters, page, selected details and row identity survive polling; latest is an explicit action',()=>{
 const {document}=dom(),root=document.querySelector('main');
 const spans=Array.from({length:20},(_,index)=>({id:`tool-${index}`,lane:'tool',round:index+1,label:`action_${index}`,start_s:index,end_s:index+.1,duration_s:.1,status:'complete'}));
 const data=()=>({execution_trace:{duration_s:30,spans}});
 renderExecutionTrace(root,data());root.querySelector('[data-trace-lane=tool]').click();root.querySelector('[data-trace-page=next]').click();
 const row=root.querySelector('[data-call-span=tool-8]');row.click();root.querySelector('.trace-identifiers').open=true;
 spans[8]={...spans[8],label:'updated_action',duration_s:.25};spans.push({...spans[19],id:'tool-20',start_s:20,end_s:20.1,round:21});
 renderExecutionTrace(root,data());
 assert.equal(root.dataset.tracePage,'1');assert.equal(root.dataset.traceLane,'tool');assert.equal(root.dataset.traceView,'calls');
 assert.equal(root.querySelector('[data-call-span=tool-8]'),row);assert.equal(row.getAttribute('aria-pressed'),'true');
 assert.match(row.textContent,/updated_action.*250 ms/);assert.match(root.querySelector('.trace-detail').textContent,/updated_action/);
 assert.equal(root.querySelector('.trace-identifiers').open,true);
 assert.equal(root.querySelectorAll('.trace-call-row').length,8);
 root.querySelector('[data-trace-page=latest]').click();assert.equal(root.dataset.tracePage,'2');assert.equal(root.querySelectorAll('.trace-call-row').length,5);
 root.querySelector('.trace-round').value='9';root.querySelector('.trace-round').onchange();
 assert.equal(root.dataset.tracePage,'0');assert.equal(root.querySelectorAll('.trace-call-row').length,1);assert.match(root.querySelector('.trace-call-row').textContent,/updated_action/);
 root.querySelector('[data-trace-view=time]').click();renderExecutionTrace(root,data());assert.equal(root.dataset.traceView,'time');assert.equal(root.querySelector('.trace-round').value,'9');
});
