import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createPlanLibrary} from '../src/lab_plans.js';
import {revisedPlanSpec} from '../src/lab_plan_methods.js';
const plan=id=>({id,spec:{backend:'robodojo',robot:'arx_x5',seeds:[42],method_ids:['m'],tasks:['a']},methods:{m:{recipe:{name:'纯视觉方法'}}},attempts:[{key:'a',supported:true}]});
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test('a saved plan exposes its frozen methods and preserves the evaluation matrix when deriving',async()=>{
 const value=plan('p0');value.methods.m.recipe.agent={harness:'uni_robot_agent',model:'qwen4-max',timeout_s:300};value.spec.method_ids.push('m2');value.methods.m2={recipe:{name:'另一种方法'}};
 Object.assign(value.spec,{execution_order:'method_first',seeds:[42,7],tasks:null,max_wall_time_s:3600,official_adapters:{m:{configuration:'old'},m2:{configuration:'keep'}}});
 let selection;const f=fixture({loadPlan:async()=>value,editMethod:(p,id)=>selection=[p.id,id]});
 await f.library.select('p0');
 const cards=f.root.querySelectorAll('.plan-method-card');assert.equal(cards.length,2);assert.match(cards[0].textContent,/qwen4-max.*300 秒/);
 f.click('编辑方法');assert.deepEqual(selection,['p0','m']);
 const spec=revisedPlanSpec(value,'m','m3');assert.deepEqual(spec.method_ids,['m3','m2']);assert.equal(spec.method_id,'m3');
 assert.deepEqual(spec.tasks,['a']);assert.deepEqual(spec.seeds,[42,7]);assert.equal(spec.max_wall_time_s,3600);
 assert.deepEqual(spec.official_adapters,{m2:{configuration:'keep'}});assert.deepEqual(value.spec.method_ids,['m','m2']);
});
function fixture(options={}){
 const {document,Event}=dom(),root=document.querySelector('main');let selected;
 const library=createPlanLibrary({root,startButton:document.createElement('button'),loadList:async()=>Array.from({length:6},(_,i)=>plan('p'+i)),loadPlan:async id=>plan(id),onCreate:()=>{},onSelect:value=>selected=value,...options});
 const click=label=>{const b=[...root.querySelectorAll('button')].find(b=>b.textContent===label);assert.ok(b,label);b.click();};
 return {root,library,click,Event,get selected(){return selected;}};
}
test('checkboxes appear only in batch mode, selection spans pages and deletion requires explicit confirmation',async()=>{
 let calls=[];const f=fixture({deletePlans:async ids=>{calls.push(ids);return {deleted:ids,blocked:[]};}});
 await f.library.load();await f.library.select('p0');assert.equal(f.root.querySelectorAll('input[type=checkbox]').length,0);
 f.click('批量管理');assert.equal(f.selected,null);assert.equal(f.root.querySelectorAll('input[type=checkbox]').length,4);
 f.root.querySelector('[data-plan-id=p0]').click();f.click('下一页');f.root.querySelector('[data-plan-id=p4]').click();
 f.click('删除所选');assert.equal(calls.length,0);assert.match(f.root.querySelector('.lab-plan-delete-confirm').textContent,/2 份计划/);
 f.click('确认删除');await flush();assert.deepEqual(calls,[['p0','p4']]);assert.equal(f.library.getSelected(),null);
 assert.equal(f.root.querySelectorAll('input[type=checkbox]').length,0);assert.match(f.root.textContent,/已删除 2 份计划/);
});
test('rename persists display name, keeps method/spec/selection and renders text safely',async()=>{
 let saved;const f=fixture({renamePlan:async(id,name,expected)=>{saved={id,name,expected};return {id,display_name:name};}});
 await f.library.load();await f.library.select('p0');
 f.click('重命名');const input=f.root.querySelector('.lab-plan-rename input');input.value='<b>新计划</b>';
 f.root.querySelector('.lab-plan-rename').dispatchEvent(new f.Event('submit',{bubbles:true,cancelable:true}));await flush();
 assert.deepEqual(saved,{id:'p0',name:'<b>新计划</b>',expected:null});
 assert.equal(f.selected.id,'p0');assert.equal(f.selected.methods.m.recipe.name,'纯视觉方法');assert.deepEqual(f.selected.attempts,plan('p0').attempts);
 assert.equal(f.root.querySelector('[data-plan-id=p0] strong').textContent,'<b>新计划</b>');assert.equal(f.root.querySelector('[data-plan-id=p0] b'),null);
});
test('delete failures preserve remaining selections and cannot remove an active plan from UI',async()=>{
 const f=fixture({deletePlans:async()=>({deleted:['p0'],blocked:[{id:'p1',message:'当前测评正在使用此计划。'}]})});
 await f.library.load();f.click('批量管理');f.root.querySelector('[data-plan-id=p0]').click();f.root.querySelector('[data-plan-id=p1]').click();
 f.click('删除所选');f.click('确认删除');await flush();
 assert.equal(f.root.querySelector('[data-plan-id=p0]'),null);assert.ok(f.root.querySelector('[data-plan-id=p1]'));
 assert.equal(f.root.querySelector('[data-plan-select=p1]').checked,true);assert.match(f.root.textContent,/1 份保留/);
});
test('cancel never sends a deletion and duplicate confirmation cannot submit twice',async()=>{
 let resolve,calls=0;const f=fixture({deletePlans:ids=>{calls++;return new Promise(done=>resolve=()=>done({deleted:ids,blocked:[]}));}});
 await f.library.load();f.click('批量管理');f.root.querySelector('[data-plan-id=p0]').click();f.click('删除所选');f.click('取消');assert.equal(calls,0);
 f.click('删除所选');f.click('确认删除');f.click('正在删除…');assert.equal(calls,1);resolve();await flush();
});

test('a late plan response cannot enable launching during batch management',async()=>{
 let complete;const f=fixture({loadPlan:id=>new Promise(resolve=>complete=()=>resolve(plan(id))),deletePlans:async()=>({deleted:[]})});
 await f.library.load();const loading=f.library.select('p0');f.click('批量管理');complete();await loading;
 assert.equal(f.selected,null);assert.equal(f.library.getSelected().id,'p0');
 f.click('完成管理');assert.equal(f.selected.id,'p0');
});
