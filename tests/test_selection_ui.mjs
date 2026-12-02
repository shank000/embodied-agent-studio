import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {installSelectionUI} from '../src/selection_ui.js';
import {publishLabJob} from '../src/lab_job_state.js';
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
// LinkeDOM dispatches only the bubbling phase. Run the registered capture
// handler before the target's native listeners, matching browser event order.
function captureClicks(list,Event){
 const add=list.addEventListener.bind(list);let capture;
 list.addEventListener=(type,callback,options)=>{if(type==='click'&&options===true)capture=callback;else add(type,callback,options);};
 return target=>{const event=new Event('click',{bubbles:true,cancelable:true});Object.defineProperty(event,'target',{value:target});capture?.(event);if(!event.defaultPrevented)target.click();};
}
const method=id=>`<article class="lab-method-card" data-method-id="${id}"><label><input name="method_ids" type="checkbox" value="${id}"><span><strong>${id}</strong></span></label><div class="lab-method-actions"><button type="button">查看完整配置</button></div></article>`;

test('method cards select singly by click or keyboard; multiple selection is explicit and survives finishing',async()=>{
 const {document,Event}=dom(`<section id="lab-view"><details open><fieldset class="lab-methods"><div class="lab-method-toolbar"><button>全选</button><button>删除所选</button></div><div id="lab-method-list">${method('one')}${method('two')}</div></fieldset></details></section>`);
 const list=document.getElementById('lab-method-list'),scope=document.querySelector('.lab-methods');
 const click=captureClicks(list,Event);
 let changed=0,viewed=0;list.addEventListener('change',()=>changed++);list.querySelector('button').addEventListener('click',()=>viewed++);
 const stop=installSelectionUI(document),labels=list.querySelectorAll('label'),inputs=list.querySelectorAll('input');
 assert.equal(scope.dataset.selectionMode,'single');click(labels[0]);assert.equal(inputs[0].checked,true);assert.notEqual(inputs[1].checked,true);
 click(labels[1]);assert.equal(inputs[0].checked,false);assert.equal(inputs[1].checked,true);assert.equal(changed,3);
 const keyboard=new Event('keydown',{bubbles:true,cancelable:true});keyboard.key='Enter';labels[0].dispatchEvent(keyboard);assert.equal(inputs[0].checked,true);assert.equal(inputs[1].checked,false);
 list.querySelector('button').click();assert.equal(viewed,1);assert.equal(inputs[0].checked,true);
 const toggle=scope.querySelector('.selection-toggle');toggle.click();assert.equal(scope.dataset.selectionMode,'batch');assert.equal(labels[0].hasAttribute('role'),false);
 inputs[1].checked=true;inputs[1].dispatchEvent(new Event('change',{bubbles:true}));await tick();assert.match(scope.querySelector('.selection-count').textContent,/2/);
 toggle.click();assert.equal(inputs[0].checked,true);assert.equal(inputs[1].checked,true);assert.equal(labels[1].getAttribute('aria-pressed'),'true');
 click(labels[1]);assert.equal(inputs[0].checked,false);assert.equal(inputs[1].checked,true);
 stop();
});

test('record browsing and batch deletion stay separate, retain active highlight and clear delete checks on exit',async()=>{
 const {document,Event}=dom('<section id="lab-view"><aside class="lab-history-side"><div class="lab-jobs-toolbar"><button>全选可删除</button><button id="delete">删除所选</button></div><div id="lab-jobs"><div class="lab-job-row"><input type="checkbox" data-job-select="one"><button data-job-id="one">记录一</button></div><div class="lab-job-row"><input type="checkbox" data-job-select="running" disabled><button data-job-id="running">运行中</button></div></div></aside><pre id="lab-evidence"></pre></section>');
 const list=document.getElementById('lab-jobs'),button=list.querySelector('button'),input=list.querySelector('input'),scope=list.parentElement;let opened=0,deleted=0;
 const click=captureClicks(list,Event);
 button.addEventListener('click',()=>{opened++;publishLabJob(document,{id:'one'});});
 const selected=new Set();input.addEventListener('change',()=>{if(input.checked)selected.add('one');else selected.delete('one');});
 document.getElementById('delete').addEventListener('click',()=>deleted++);
 const stop=installSelectionUI(document);button.click();await tick();assert.equal(opened,1);assert.equal(selected.size,0);assert.equal(button.getAttribute('aria-current'),'true');
 scope.querySelector('.selection-toggle').click();click(button);await tick();assert.equal(opened,1);assert.equal(input.checked,true);assert.equal(selected.size,1);assert.equal(deleted,0);
 click(list.querySelector('[data-job-id=running]'));assert.notEqual(list.querySelector('[data-job-select=running]').checked,true);
 scope.querySelector('.selection-toggle').click();assert.equal(selected.size,0);assert.equal(input.checked,false);assert.equal(button.getAttribute('aria-current'),'true');
 const row=list.firstElementChild;list.replaceChildren(row);await tick();assert.equal(scope.querySelectorAll('.selection-toggle').length,1);
 stop();
});

test('result filters and original batch controls remain owned by the application, including archive visibility',async()=>{
 const {document}=dom('<aside class="log-list-panel"><label>筛选<select><option value="全部">全部</option></select></label><div id="result-batch-controls"><label><input type="checkbox" id="select-all">全选</label><button id="delete">删除所选</button></div><div id="run-list"><div class="run-select-row"><label class="run-select-control"><input type="checkbox"></label><button class="run-list-item selected">结果</button></div></div></aside>');
 const controls=document.getElementById('result-batch-controls'),stop=installSelectionUI(document),toggle=document.querySelector('.selection-toggle');
 assert.equal(controls,document.getElementById('result-batch-controls'));assert.equal(document.querySelectorAll('.selection-toggle').length,1);
 controls.hidden=true;await tick();assert.equal(toggle.parentElement.hidden,true);
 controls.hidden=false;await tick();assert.equal(toggle.parentElement.hidden,false);assert.equal(document.querySelector('select').value,'全部');stop();
});
