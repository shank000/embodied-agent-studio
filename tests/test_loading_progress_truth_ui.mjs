import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {parseHTML} from 'linkedom';
import postcss from 'postcss';
import {parseSeedList} from '../src/lab_evaluation_setup.js';
const source=readFileSync(new URL('../src/loading_progress.js',import.meta.url),'utf8').replace(/\bexport /g,'');
const css=postcss.parse(readFileSync(new URL('../src/workspace_portal.css',import.meta.url),'utf8'));
function fixture(cancelWait=async()=>({})){
 const {document}=parseHTML('<section id="tieract-context"></section><aside id="studio-library"></aside>');
 const listeners={},timers=[],calls=[];let now=100000;
 const scope=vm.createContext({document,window:{addEventListener:(type,fn)=>listeners[type]=fn},setInterval:fn=>timers.push(fn),Date:{now:()=>now},cancelWait,
  request:async(...args)=>calls.push(args),state:{backend:{engine_id:'mujoco'}}});
 vm.runInContext(source+';initLoadingProgress({request,cancelWait,getState:()=>state});',scope);
 const render=operation=>{scope.state.load_operation=operation;vm.runInContext('renderLoadingProgress(state)',scope);};
 const snapshot=state=>{scope.state=state;vm.runInContext('renderLoadingProgress(state)',scope);};
 return {document,scope,listeners,calls,render,snapshot,tick(seconds){now+=seconds*1000;timers.forEach(fn=>fn());},get meter(){return document.querySelector('.loading-meter');},q:selector=>document.querySelector(selector)};
}
const operation=(extra={})=>({id:'load-1',status:'running',stage:'scene',started_at:10,elapsed_s:8,history:[{stage:'runtime'},{stage:'scene'}],...extra});
function assertUnknown(f){
 assert.equal(f.meter.hidden,false);
 assert.equal(f.meter.dataset.mode,'indeterminate');
 assert.equal(f.meter.hasAttribute('aria-valuenow'),false);
 assert.match(f.meter.getAttribute('aria-valuetext'),/完成进度未知/);
 assert.doesNotMatch(f.q('#loading-progress').textContent,/%/);
}
test('every incomplete stage is indeterminate even with later or succeeded history',()=>{
 const f=fixture();assert.equal(f.meter.hasAttribute('aria-valuenow'),false);
 for(const stage of ['queued','backend','dependencies','runtime','scene','frame','validation','commit','succeeded','unknown']){
  f.render(operation({stage,history:[{stage:'succeeded'}]}));assertUnknown(f);
 }
 assert.equal(f.calls.length,0);assert.equal(f.q('time').textContent,'已用 8 秒');f.tick(7);assert.equal(f.q('time').textContent,'已用 15 秒');
 assert.equal(f.meter.hasAttribute('aria-valuenow'),false,'elapsed time cannot generate progress');
});
test('resource/workspace waits and unconfirmed states never expose a numeric completion',()=>{
 const f=fixture();
 f.snapshot({resource_wait:{status:'waiting',request_id:'q',position:2,elapsed_s:4,reason:'waiting for capacity'}});assertUnknown(f);
 assert.match(f.q('.loading-reason').textContent,/队列位置 2/);
 f.snapshot({workspace:{queue:{status:'waiting',position:1,elapsed_s:5}}});assertUnknown(f);
 f.snapshot({});assertUnknown(f);assert.match(f.q('.loading-label').textContent,/核对/);
 f.snapshot({load_operation:operation({status:'unconfirmed',stage:'frame'})});assertUnknown(f);
});
test('only confirmed success exposes 100 and a subsequent load removes it',()=>{
 const f=fixture();f.render(operation({status:'succeeded',stage:'succeeded',elapsed_s:21}));
 assert.equal(f.meter.hidden,false);assert.equal(f.meter.dataset.mode,'determinate');assert.equal(f.meter.getAttribute('aria-valuenow'),'100');
 assert.equal(f.meter.querySelector('span').style.width,'100%');assert.equal(f.q('#loading-progress').parentElement.id,'studio-library');
 f.render(operation({id:'load-2',stage:'runtime'}));assertUnknown(f);assert.equal(f.q('#loading-progress').parentElement.id,'tieract-context');
 assert.equal(f.q('ol').textContent,'启动运行时加载机器人与场景');assert.equal(f.calls.length,0);
});

test('failed/cancelled states clear values and stop the CSS sweep, even after succeeded history',()=>{
 const f=fixture(),animationSelectors=[];
 css.walkRules(rule=>{if(rule.nodes.some(node=>node.type==='decl'&&/^animation(?:-name)?$/.test(node.prop)))animationSelectors.push(rule.selector);});
 assert.ok(animationSelectors.includes('.loading-meter[data-mode=indeterminate] span'));
 for(const status of ['failed','cancelled','canceled','interrupted','aborted']){
  f.render(operation());assertUnknown(f);
  f.render(operation({status,stage:'resource_wait',history:[{stage:'succeeded'}],error:'original failure',elapsed_s:9}));
  assert.equal(f.meter.hidden,true);assert.equal(f.meter.dataset.mode,'stopped');
  assert.equal(f.meter.hasAttribute('aria-valuenow'),false);assert.equal(f.meter.querySelector('span').style.width,'0%');
  for(const selector of animationSelectors)assert.equal(f.meter.querySelector('span').matches(selector),false,'terminal span matches no animation rule');
  assert.equal(f.q('.loading-error').textContent,'original failure');f.tick(10);assert.equal(f.q('time').textContent,'已用 9 秒');
 }
 f.render(operation({status:'failed',cancelled:true}));assert.equal(f.q('.loading-label').textContent,'已取消等待');
 f.render(operation({status:'succeeded'}));f.render(operation({status:'failed'}));assert.equal(f.meter.hasAttribute('aria-valuenow'),false);
});
test('cancellation stays unknown until confirmed and remains single-submit',async()=>{
 let resolve,cancels=0;const response=new Promise(done=>resolve=done),f=fixture(async()=>{cancels++;return response;});
 f.snapshot({resource_wait:{status:'waiting',request_id:'q',elapsed_s:5}});
 f.q('.loading-cancel').click();f.q('.loading-cancel').click();assert.equal(cancels,1);assertUnknown(f);
 assert.match(f.q('.loading-reason').textContent,/提交取消请求/);
 resolve({operation:operation({id:'q',status:'failed',cancelled:true,stage:'resource_wait'})});
 for(let i=0;i<20;i++)await Promise.resolve();
 assert.equal(f.meter.hidden,true);assert.equal(f.meter.dataset.mode,'stopped');assert.equal(f.meter.hasAttribute('aria-valuenow'),false);
 assert.equal(f.q('.loading-label').textContent,'已取消等待');assert.equal(f.calls.length,0);
});
test('meter rendering preserves explicit retry interlock and older operation rejection',async()=>{
 const f=fixture();f.render(operation({status:'failed',action:'backend_select',target:{engine_id:'mujoco'}}));
 f.scope.state.backend_switching=true;f.q('.loading-retry').click();await Promise.resolve();assert.equal(f.calls.length,0);
 f.scope.state.backend_switching=false;f.q('.loading-retry').click();await Promise.resolve();assert.equal(f.calls.length,1);
 f.listeners['tieract-loading']({detail:operation({id:'new',started_at:30})});assertUnknown(f);
 f.render(operation({id:'old',started_at:10,status:'succeeded'}));assertUnknown(f);
 assert.equal(f.calls.length,1,'status updates must not resubmit writes');
});
test('Lab measured attempt progress remains 3/3 rather than becoming indeterminate',()=>{
 const lab=readFileSync(new URL('../src/lab.js',import.meta.url),'utf8').replace(/^import .*;\s*$/gm,'').replace(/\bexport /g,'');
 const scope=vm.createContext({parseSeedList});vm.runInContext(lab,scope);
 const measured=vm.runInContext("evaluationProgress({status:'completed',attempts:[{status:'completed'},{status:'failed'},{status:'cancelled'}]})",scope);
 assert.equal(measured.done,3);assert.equal(measured.total,3);assert.equal(measured.percent,100);
 assert.match(lab,/bar\.setAttribute\('aria-valuenow',String\(progress\.done\)\)/);
});

test('terminal labels and controls do not imply ongoing work',()=>{
 const f=fixture();
 f.render(operation({stage:'succeeded'}));
 assert.equal(f.q('.loading-label').textContent,'正在核对加载结果');
 assertUnknown(f);
 for(const status of ['failed','cancelled','canceled','interrupted','aborted']){
  f.render(operation({status,stage:'resource_wait',label:'stale loading label'}));
  assert.equal(f.q('.loading-cancel').hidden,true);
  assert.equal(f.q('.loading-label').textContent,status==='failed'?'加载失败':['cancelled','canceled'].includes(status)?'已取消等待':'加载已中断');
 }
});
