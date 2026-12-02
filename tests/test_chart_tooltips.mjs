import test from 'node:test';
import assert from 'node:assert/strict';
import {parseHTML} from 'linkedom';
import {installChartTooltips} from '../src/chart_tooltips.js';

function chart(){
  const {document,window}=parseHTML(`<html><body><svg class="metric-chart" viewBox="0 0 640 265" aria-label="模型调用耗时"><g class="chart-grid"><line y1="20"/><line y1="207"/></g><g class="chart-series"><circle cx="65" cy="207"><title>第 1 轮 / 调用 1：0</title></circle><circle cx="342" cy="60"><title>第 3 轮 / 调用 4：120.35</title></circle></g></svg></body></html>`);
  const svg=document.querySelector('svg');svg.getBoundingClientRect=()=>({left:0,top:0,width:640,height:265});
  for(const point of svg.querySelectorAll('circle'))point.getBoundingClientRect=()=>({left:Number(point.getAttribute('cx')),top:Number(point.getAttribute('cy')),width:8,height:8});
  const stop=installChartTooltips(document);
  function event(type,target,props){const e=new window.Event(type,{bubbles:true,cancelable:true});Object.assign(e,props);target.dispatchEvent(e);}
  return {document,window,svg,stop,event};
}
test('hover selects the nearest recorded point, preserving zero and exact displayed values',()=>{
  const f=chart(),tip=f.document.querySelector('[role=tooltip]');
  f.event('pointermove',f.svg,{clientX:70,clientY:180,pointerType:'mouse'});
  assert.equal(tip.hidden,false);assert.match(tip.textContent,/第 1 轮 \/ 调用 1/);assert.match(tip.textContent,/0 秒/);
  f.event('pointermove',f.svg,{clientX:330,clientY:100,pointerType:'mouse'});
  assert.match(tip.textContent,/第 3 轮 \/ 调用 4/);assert.match(tip.textContent,/120\.35 秒/);
  assert.equal(f.svg.querySelector('.chart-hover-guide').getAttribute('x1'),'342');
  assert.equal(f.svg.querySelectorAll('.chart-point-active').length,1);
  assert.equal(f.svg.querySelectorAll('circle').length,2,'missing rounds are not invented');
  f.stop();
});
test('keyboard and escape expose and dismiss the same recorded values',()=>{
  const f=chart(),list=[...f.svg.querySelectorAll('circle')],tip=f.document.querySelector('[role=tooltip]');
  f.event('focusin',list[0],{});assert.equal(tip.hidden,false);
  f.event('keydown',list[0],{key:'ArrowRight'});
  assert.equal(list[1].getAttribute('tabindex'),'0');assert.equal(list[0].getAttribute('tabindex'),'-1');
  assert.match(tip.textContent,/120\.35 秒/);
  f.event('keydown',list[1],{key:'Escape'});assert.equal(tip.hidden,true);assert.equal(f.svg.querySelector('.chart-hover-guide'),null);
  f.stop();
});
test('changing the selected experiment clears detached chart feedback',async()=>{
  const f=chart();f.event('pointermove',f.svg,{clientX:70,clientY:180,pointerType:'mouse'});
  f.svg.remove();await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(f.document.querySelector('[role=tooltip]').hidden,true);f.stop();
});
