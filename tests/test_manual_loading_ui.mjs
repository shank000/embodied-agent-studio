import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {dom} from './dom_fixture.mjs';
import {mountPageNavigation} from './page_navigation_fixture.mjs';
import {marked} from 'marked';
const shell=readFileSync(new URL('../src/manual.js',import.meta.url),'utf8');
const documents={start:'# First task\n## Step\n![diagram](/fixture.png)',apis:'# APIs',qwen:'# Qwen\nQWEN_FIXTURE',harness:'# Harness',router:'# Router',troubleshooting:'# Troubleshooting',training:'# Training',community:'# Community',native:'# Native',autonomy:'# Autonomy',usage:'# Usage'};
const resource={documents,parseManual:source=>marked.parse(source)};
const deferred=()=>{let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});return {promise,resolve,reject};};
const flush=async()=>{for(let i=0;i<15;i++)await Promise.resolve();};
function setup(loader){
 const {document,window}=dom('<nav class="workspace-nav"><button data-page="workspace">Workspace</button><button data-page="lab">Lab</button></nav><section id="workspace-view"></section><section id="lab-view" hidden></section>');
 let loads=0,focuses=0,selected='workspace';
 const context=vm.createContext({document,navigator:{},fixtureLoader:()=>{loads++;return loader();}});
 vm.runInContext(shell.replace(/^import .*;$/gm,'').replace(/\bexport /g,''),context);
 const api=vm.runInContext('initManual({loadContent:fixtureLoader})',context);
 for(const button of document.querySelectorAll('[data-page]'))button.addEventListener('click',()=>{
  selected=button.dataset.page;
  for(const page of ['workspace','lab','manual'])document.querySelector('#'+page+'-view').hidden=selected!==page;
 });
 document.querySelector('#manual-article').focus=()=>{focuses++;};
 return {document,window,api,get loads(){return loads;},get focuses(){return focuses;},get selected(){return selected;},click:s=>document.querySelector(s).click()};
}
test('mounts navigation/reference targets without importing prose, parser or images',async()=>{
 const ui=setup(()=>resource);
 assert.ok(ui.document.querySelector('[data-page="manual"]'));
 assert.ok(ui.document.querySelector('#manual-reference'));assert.ok(ui.document.querySelector('[data-topic="training"]'));
 await flush();assert.equal(ui.loads,0);assert.equal(ui.document.querySelector('#manual-view img'),null);
 assert.equal(ui.document.querySelector('#manual-view').hidden,true);assert.doesNotMatch(shell,/^import .*marked|^import .*\?raw/m);
});
test('rapid entry loads once, retains reference nodes and cross-module chapter selection',async()=>{
 const wait=deferred(),ui=setup(()=>wait.promise),reference=ui.document.querySelector('#manual-reference'),evidence=ui.document.createElement('p');
 evidence.textContent='workspace contract';reference.append(evidence);
 ui.click('[data-page="manual"]');ui.click('[data-topic="training"]');ui.click('[data-page="manual"]');
 await flush();assert.equal(ui.loads,1);assert.equal(ui.document.querySelector('#manual-view').getAttribute('aria-busy'),'true');
 wait.resolve(resource);await ui.api.load();
 assert.match(ui.document.querySelector('.manual-article-body').textContent,/Training/);assert.equal(reference.firstChild,evidence);
 const rendered=ui.document.querySelector('.manual-article-body').firstChild;
 ui.click('[data-page="workspace"]');ui.click('[data-page="manual"]');await flush();
 assert.equal(ui.loads,1);assert.equal(ui.document.querySelector('.manual-article-body').firstChild,rendered);
});

test('leaving during import cannot steal focus or navigate back',async()=>{
 const wait=deferred(),ui=setup(()=>wait.promise);
 ui.click('[data-page="manual"]');ui.click('[data-topic="training"]');ui.click('[data-page="workspace"]');
 wait.resolve(resource);await ui.api.load();
 assert.equal(ui.selected,'workspace');assert.equal(ui.document.querySelector('#manual-view').hidden,true);assert.equal(ui.focuses,0);
 ui.click('[data-page="manual"]');await flush();assert.equal(ui.loads,1);assert.match(ui.document.querySelector('.manual-article-body').textContent,/Training/);
});
test('search during import applies the newest query to full text',async()=>{
 const wait=deferred(),ui=setup(()=>wait.promise),input=ui.document.querySelector('#manual-search');
 ui.click('[data-page="manual"]');input.value='absent';input.dispatchEvent(new ui.window.Event('input'));
 input.value='QWEN_FIXTURE';input.dispatchEvent(new ui.window.Event('input'));
 wait.resolve(resource);await ui.api.load();
 assert.equal(ui.loads,1);assert.equal(ui.document.querySelector('[data-topic="qwen"]').hidden,false);
 assert.equal(ui.document.querySelector('[data-topic="training"]').hidden,true);
 assert.match(ui.document.querySelector('.manual-article-body').textContent,/QWEN_FIXTURE/);
});
test('failed/incomplete imports remain retryable without changing navigation',async()=>{
 let attempt=0;const ui=setup(()=>{attempt++;if(attempt===1)throw Error('offline');if(attempt===2)return {};return resource;});
 ui.click('[data-page="manual"]');await ui.api.load();
 assert.match(ui.document.querySelector('#manual-load-status').textContent,/offline/);
 assert.equal(ui.document.querySelector('#manual-load-status button').hidden,false);
 ui.click('#manual-load-status button');await ui.api.load();assert.match(ui.document.querySelector('#manual-load-status').textContent,/资源不完整/);
 ui.click('#manual-load-status button');await ui.api.load();
 assert.equal(ui.loads,3);assert.equal(ui.selected,'manual');assert.equal(ui.document.querySelector('#manual-load-status').hidden,true);
});
test('initial #manual and back/forward hash transitions keep existing routing during import',async()=>{
 const wait=deferred(),ui=setup(()=>wait.promise);
 const navigation=mountPageNavigation(ui.document,ui.window,'#manual');
 await flush();assert.equal(ui.loads,1);assert.equal(ui.selected,'manual');
 navigation.restoreHash('#/lab/plans');assert.equal(ui.selected,'lab');
 wait.resolve(resource);await ui.api.load();assert.equal(ui.selected,'lab');assert.equal(ui.focuses,0);
 navigation.restoreHash('#/manual');await flush();
 assert.equal(ui.selected,'manual');assert.equal(ui.loads,1);
});
