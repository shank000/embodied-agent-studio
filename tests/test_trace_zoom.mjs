import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {renderExecutionTrace} from '../src/execution_trace.js';
import {constrainTraceWindow,scaleTraceWindow} from '../src/trace_zoom.js';

const fixture=()=>{
  const {document,window}=dom(),root=document.querySelector('main');
  const data={run_id:'run-a',execution_trace:{duration_s:1000,spans:[
    {id:'model',lane:'model',label:'long_model',round:1,start_s:0,end_s:900,duration_s:900,status:'complete'},
    {id:'tool',lane:'tool',label:'execute_action_with_collision_check',round:2,start_s:900,end_s:900.005,duration_s:.005,status:'complete'},
    {id:'env',lane:'environment',label:'环境核验',round:2,start_s:900.001,end_s:900.01,duration_s:.009,status:'complete'}]}};
  renderExecutionTrace(root,data);root.querySelector('[data-trace-view=time]').click();
  const chart=root.querySelector('.trace-chart'),nav=root.querySelector('.trace-navigator');
  nav.getBoundingClientRect=()=>({left:100,width:1000});nav.setPointerCapture=()=>{};nav.releasePointerCapture=()=>{};
  root.querySelector('.trace-zoom-plot').getBoundingClientRect=()=>({left:100,width:1000});
  const pointer=(target,x)=>({target,clientX:x,pointerId:1,button:0,preventDefault(){}});
  const range=()=>[Number(Number(chart.dataset.windowStart).toFixed(8)),Number(Number(chart.dataset.windowEnd).toFixed(8))];
  return {document,window,root,chart,nav,data,pointer,range};
};
test('zoom retains its anchor, respects domain bounds and supports millisecond ranges',()=>{
  assert.deepEqual(scaleTraceWindow([0,1000],[0,1000],.5,.75),[375,875]);
  assert.deepEqual(constrainTraceWindow(950,1050,[0,1000]),[900,1000]);
  assert.deepEqual(constrainTraceWindow(-50,50,[0,1000]),[0,100]);
  const tiny=scaleTraceWindow([899,901],[0,1000],.00001);assert.ok(tiny[1]-tiny[0]>=.00099);
});
test('dragging a range then panning or resizing preserves duration fidelity and clips crossing calls',()=>{
  const {root,nav,data,pointer,range}=fixture(),original=JSON.stringify(data);
  // Selecting outside the full selection is equivalent to brushing the navigator.
  nav.onpointerdown(pointer(nav,900));nav.onpointermove(pointer(nav,1050));nav.onpointerup(pointer(nav,1050));
  assert.deepEqual(range(),[800,950]);
  const model=root.querySelector('[data-span=model]');assert.equal(model.style.left,'0%');assert.ok(Math.abs(parseFloat(model.style.width)-100/150*100)<1e-6);
  const pan=root.querySelector('[data-drag=pan]');nav.onpointerdown(pointer(pan,950));nav.onpointermove(pointer(pan,1000));nav.onpointerup(pointer(pan,1000));assert.deepEqual(range(),[850,1000]);
  const end=root.querySelector('[data-drag=end]');nav.onpointerdown(pointer(end,1100));nav.onpointermove(pointer(end,1050));nav.onpointerup(pointer(end,1050));assert.deepEqual(range(),[850,950]);
  const start=root.querySelector('[data-drag=start]');nav.onpointerdown(pointer(start,950));nav.onpointermove(pointer(start,970));nav.onpointercancel(pointer(start,970));assert.deepEqual(range(),[850,950]);
  assert.equal(JSON.stringify(data),original);
});
test('focus selected short calls, preserve live viewport and navigation nodes, reset scope explicitly',()=>{
  const {root,chart,nav,data,range}=fixture();
  root.querySelector('[data-span=tool]').click();root.querySelector('[data-zoom=selected]').click();
  assert.ok(range()[1]-range()[0]<.02);assert.ok(parseFloat(root.querySelector('[data-span=tool]').style.width)>39);
  assert.equal(root.querySelector('[data-span=tool]').getAttribute('data-narrow'),'false');
  const saved=range();renderExecutionTrace(root,{...data,execution_trace:{...data.execution_trace,duration_s:1100}});
  assert.deepEqual(range(),saved);assert.equal(chart.querySelector('.trace-navigator'),nav);
  root.querySelector('[data-zoom=reset]').click();assert.deepEqual(range(),[0,1100]);
  root.querySelector('[data-zoom=in]').click();root.querySelector('.trace-round').value='2';root.querySelector('.trace-round').onchange();assert.deepEqual(range(),[900,900.01]);
  renderExecutionTrace(root,{...data,run_id:'run-b'});assert.deepEqual(range(),[900,900.01]);
});
test('only Alt wheel over the plot changes zoom; normal page wheel and browser zoom remain native',()=>{
  const {window,root,nav,range}=fixture();
  const wheel=(target,options={})=>{const event=new window.Event('wheel',{bubbles:true,cancelable:true});Object.assign(event,{deltaY:-120,deltaMode:0,clientX:600,altKey:false,ctrlKey:false,...options});target.dispatchEvent(event);return event;};
  assert.equal(wheel(nav).defaultPrevented,false);assert.deepEqual(range(),[0,1000]);
  assert.equal(wheel(nav,{ctrlKey:true,altKey:true}).defaultPrevented,false);
  assert.equal(wheel(root.querySelector('.trace-window-heading'),{altKey:true}).defaultPrevented,false);
  assert.equal(wheel(nav,{altKey:true}).defaultPrevented,true);assert.ok(range()[1]-range()[0]<1000);
  const pan=root.querySelector('[data-drag=pan]'),before=range();nav.onkeydown({key:'ArrowRight',target:pan,preventDefault(){}});assert.ok(range()[0]>before[0]);
  nav.onkeydown({key:'Home',target:pan,preventDefault(){}});assert.deepEqual(range(),[0,1000]);
});
