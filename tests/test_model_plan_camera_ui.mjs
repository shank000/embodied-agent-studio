import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {connectionOutcome,renderConnectionResult,createDiagnosticEpoch} from '../src/model_diagnostics.js';
import {createPlanLibrary} from '../src/lab_plans.js';
import {createRouterEditor} from '../src/model_router.js';
import {initCameraGestures} from '../src/camera_gestures.js';

test('warnings, skipped checks and login files do not claim inference success',()=>{
 for(const result of [{ok:true,checks:[{status:'warning'}]},{ok:true,checks:[{status:'skipped'}]},{ok:true,checks:[{status:'ok',provider:'codex'}]},{ok:true,checks:[]}])assert.equal(connectionOutcome(result).status,'warning');
 const {document}=dom(),root=document.querySelector('main');
 renderConnectionResult(root,{ok:false,checks:[{status:'error',message:'鉴权失败（HTTP 401）',label:'qwen'}]});
 assert.equal(root.dataset.status,'error');assert.doesNotMatch(root.textContent,/HTTP|401/);
 const epoch=createDiagnosticEpoch(),a=epoch.begin();epoch.invalidate();assert.equal(epoch.current(a),false);assert.equal(epoch.current(epoch.begin()),true);
});

test('Router edit invalidates an in-flight result and prevents duplicate checks',async()=>{
 const {document,Event}=dom(),root=document.querySelector('main');let resolve,calls=0;
 const editor=createRouterEditor(root,()=>{},()=>{calls++;return new Promise(done=>resolve=done)});
 editor.load({enabled:true,targets:[{id:'a',provider:'compatible',weight:1,model:'a',base_url:'https://example.com/v1'}]});
 const pending=editor.validate();await editor.validate();assert.equal(calls,1);
 root.querySelector('[data-field=model]').value='b';root.dispatchEvent(new Event('input',{bubbles:true}));
 resolve({ok:true,checks:[{status:'ok',http_status:200}]});await pending;
 assert.equal(root.querySelector('[data-router=validation]').hidden,true);
 assert.equal(root.querySelector('[data-router=validate]').disabled,false);
});

const plan=id=>({id,spec:{backend:'mujoco',robot:'panda',seeds:[42],method_ids:['method-a'],tasks:['a'],max_steps:30,max_wall_time_s:900,record_video:true},methods:{a:{recipe:{name:'方案 A'}}},selected_count:1,attempts:[{key:'a',name:'抓取',supported:true}]});

test('saved plan selection is explicit, paginated and safe against out-of-order responses',async()=>{
 const {document}=dom(),root=document.querySelector('main'),start=document.createElement('button'),pending={};let selected=null,opens=0;
 const library=createPlanLibrary({root,startButton:start,loadList:async()=>Array.from({length:6},(_,i)=>plan('p'+i)),loadPlan:id=>new Promise(resolve=>pending[id]=resolve),onSelect:value=>{selected=value;start.disabled=!value;},onCreate:()=>opens++});
 await library.load();assert.equal(root.querySelectorAll('[data-plan-id]').length,4);assert.equal(selected,null);assert.equal(start.disabled,true);
 const first=library.select('p0'),second=library.select('p1');assert.equal(start.disabled,true);
 pending.p1(plan('p1'));await second;pending.p0(plan('p0'));await first;
 assert.equal(selected.id,'p1');assert.equal(library.getSelected().id,'p1');assert.equal(root.querySelector('[data-plan-id=p1]').getAttribute('aria-pressed'),'true');
 library.add(plan('late'),{select:false});assert.equal(selected.id,'p1');assert.equal(opens,0);
 library.clearSelection();assert.equal(start.disabled,true);
});

test('empty plan list settles without a permanent loading placeholder',async()=>{
 const {document}=dom(),root=document.querySelector('main');let opened=false;
 const library=createPlanLibrary({root,startButton:document.createElement('button'),loadList:async()=>[],loadPlan:async()=>null,onSelect:()=>{},onCreate:()=>opened=true});
 await library.load();assert.match(root.textContent,/暂无已生成计划/);assert.doesNotMatch(root.textContent,/正在读取计划/);assert.equal(opened,true);
});

test('saved plan details from a legacy workspace retain the requested storage identity',async()=>{
 const {document}=dom(),root=document.querySelector('main'),start=document.createElement('button');let selected=null,started=null;
 const stored=plan('legacy');delete stored.id;
 const library=createPlanLibrary({root,startButton:start,loadList:async()=>[{...stored,id:'legacy'}],loadPlan:async()=>stored,
  onSelect:value=>{selected=value;start.disabled=!value;},onCreate:()=>{}});
 start.addEventListener('click',()=>{started=selected.id;});
 await library.load();await library.select('legacy');start.click();
 assert.equal(started,'legacy');assert.equal(library.getSelected().id,'legacy');
 assert.deepEqual(library.getSelected().attempts,stored.attempts);assert.equal(stored.id,undefined);
 assert.doesNotMatch(root.textContent,/计划内容不完整/);
});

test('a mismatched or incomplete plan cannot enable evaluation or retain a previous selection',async()=>{
 for(const response of [plan('wrong'),{id:'wanted'},null,{id:'wanted',attempts:{}}]){
  const {document}=dom(),root=document.querySelector('main'),start=document.createElement('button');let selected=null;
  const library=createPlanLibrary({root,startButton:start,loadList:async()=>[plan('wanted')],loadPlan:async()=>response,
   onSelect:value=>{selected=value;start.disabled=!value;},onCreate:()=>{}});
  library.add(plan('previous'));assert.equal(start.disabled,false);
  await library.select('wanted');assert.equal(start.disabled,true);assert.equal(selected,null);assert.equal(library.getSelected(),null);
  assert.match(root.textContent,/计划.*不一致|计划内容不完整/);
 }
});

test('a late legacy detail response cannot replace a newly generated plan',async()=>{
 const {document}=dom(),root=document.querySelector('main');let resolve,selected;
 const library=createPlanLibrary({root,startButton:document.createElement('button'),loadList:async()=>[],loadPlan:()=>new Promise(done=>resolve=done),onSelect:value=>selected=value,onCreate:()=>{}});
 const pending=library.select('old'),old=plan('old');delete old.id;
 library.add(plan('new'));resolve(old);await pending;
 assert.equal(selected.id,'new');assert.equal(library.getSelected().id,'new');
});

test('camera right-drag never pans; explicit pan and Shift+left capture only the image',()=>{
 const {document,Event}=dom('<main><div id="toolbar"></div><img id="frame"></main>'),frame=document.querySelector('#frame'),moves=[];let captured=null,enabled=true;
 frame.setPointerCapture=id=>captured=id;frame.hasPointerCapture=id=>id===captured;frame.releasePointerCapture=()=>captured=null;
 frame.getBoundingClientRect=()=>({width:900,height:600});
 const control=initCameraGestures({frame,toolbar:document.querySelector('#toolbar'),enabled:()=>enabled,onMove:value=>moves.push(value)});
 function fire(type,props){const e=new Event(type,{cancelable:true,bubbles:true});Object.assign(e,{pointerId:1,button:0,clientX:10,clientY:10,...props});frame.dispatchEvent(e);return e;}
 const right=fire('pointerdown',{button:2});fire('pointermove',{clientX:110});assert.equal(right.defaultPrevented,false);assert.equal(captured,null);assert.equal(moves.length,0);
 fire('pointerdown',{shiftKey:true});fire('pointermove',{clientX:70,clientY:40});assert.deepEqual(moves.pop(),{pan_dx:.1,pan_dy:.05});fire('pointerup',{});assert.equal(captured,null);
 document.querySelector('[data-camera-mode=pan]').click();assert.equal(control.getMode(),'pan');fire('pointerdown',{});fire('pointermove',{clientX:40});assert.deepEqual(moves.pop(),{pan_dx:.05,pan_dy:0});
 fire('pointercancel',{});fire('pointermove',{clientX:100});assert.equal(moves.length,0);
 assert.equal(fire('wheel',{deltaY:100,ctrlKey:true}).defaultPrevented,false);
 enabled=false;fire('pointerdown',{});assert.equal(captured,null);
});
