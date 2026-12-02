import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {dom} from './dom_fixture.mjs';

const source=await readFile(new URL('../src/skills.js',import.meta.url),'utf8');
const code=source.replace(/^import .*;\n/gm,'').replaceAll('workspaceFetch(','globalThis.fixtureFetch(');
const {initSkills}=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'));
const tick=()=>new Promise(resolve=>setImmediate(resolve));

test('mobile shell keeps icon navigation and still hides non-selected views',async()=>{
 const css=await readFile(new URL('../src/ui_polish.css',import.meta.url),'utf8');
 const shell=await readFile(new URL('../src/tieract.css',import.meta.url),'utf8');
 assert.match(css,/body\.studio-ui \[hidden\]\[hidden\]\s*\{\s*display:\s*none\s*!important;/);
 assert.match(css,/@media \(max-width: 760px\) \{[\s\S]*body\.studio-ui \.rail \{\s*display:\s*flex;/);
 assert.match(shell,/@media\(max-width:680px\)\{body\.studio-ui\[data-studio-page\]\[data-studio-page\]\{--studio-rail:54px;--tieract-header:90px\}/);
});

test('skills stay inside the workspace shell and switch community/mine without leaving the workbench',async()=>{
 const {document,Event}=dom('<button data-page="skills"></button><section id="skills-view"></section>');
 const before=globalThis.document;
 globalThis.document=document;
 const paths=[];
 globalThis.fixtureFetch=async path=>{
  paths.push(path);
  return {ok:true,json:async()=>({total:path.includes('view=mine')?1:2,items:path.includes('view=mine')?[
   {id:'mine-1',title:'My Router',kind:'router',model:'model-a',environment:'RoboDojo',summary:'private',updated:'2026-11-13T00:00:00Z',author:{name:'Me'}}]:[
   {id:'skill-1',title:'Pick and place',kind:'controller',model:'model-a',environment:'LIBERO',summary:'fixture summary',updated:'2026-11-13T00:00:00Z',author:{name:'Alice'}},
   {id:'skill-2',title:'Prompt pattern',kind:'prompt',model:'model-b',environment:'RoboDojo',summary:'fixture summary',updated:'2026-11-13T00:00:00Z',author:{name:'Bob'}}]})};
 };
 try{
  initSkills();
  document.querySelector('[data-page=skills]').dispatchEvent(new Event('click'));
  await tick();await tick();
  const host=document.querySelector('#skills-view');
  assert.match(host.textContent,/Pick and place/);assert.match(host.textContent,/Prompt pattern/);
  assert.match(host.querySelector('.skills-status').textContent,/2 \/ 2 项/);
  assert.equal(host.querySelectorAll('.skill-row').length,2);
  assert.equal(host.querySelector('.skill-row-link').getAttribute('href'),'/skills');
  assert.equal(host.querySelector('.skills-manage').getAttribute('href'),'/skills');
  host.querySelector('[data-skills-view=mine]').click();
  await tick();await tick();
  assert.ok(paths.some(path=>path.includes('view=mine')));
  assert.match(host.textContent,/My Router/);assert.doesNotMatch(host.textContent,/Pick and place/);
  assert.equal(host.querySelector('[data-skills-view=mine]').getAttribute('aria-selected'),'true');
 }finally{
  if(before===undefined)delete globalThis.document;else globalThis.document=before;
  delete globalThis.fixtureFetch;
 }
});

test('skills read failure is contained and can be retried',async()=>{
 const {document,Event}=dom('<button data-page="skills"></button><section id="skills-view"></section>');
 const before=globalThis.document;globalThis.document=document;
 let fail=true;
 globalThis.fixtureFetch=async()=>{
  if(fail)throw Error('fixture offline');
  return {ok:true,json:async()=>({total:0,items:[]})};
 };
 try{
  initSkills();
  document.querySelector('[data-page=skills]').dispatchEvent(new Event('click'));
  await tick();await tick();
  const host=document.querySelector('#skills-view'),status=host.querySelector('.skills-status');
  assert.match(status.textContent,/fixture offline/);assert.equal(status.dataset.error,'true');
  assert.equal(host.querySelectorAll('.skill-row').length,0);
  fail=false;host.querySelector('#skills-retry').click();await tick();await tick();
  assert.equal(status.dataset.error,'false');assert.match(status.textContent,/0 项/);
 }finally{
  if(before===undefined)delete globalThis.document;else globalThis.document=before;
  delete globalThis.fixtureFetch;
 }
});

test('switching tabs during a slow read ignores the stale response and loads the new view',async()=>{
 const {document,Event}=dom('<button data-page="skills"></button><section id="skills-view"></section>');
 const before=globalThis.document;globalThis.document=document;
 let release;const gate=new Promise(resolve=>release=resolve),paths=[];
 globalThis.fixtureFetch=async path=>{
  paths.push(path);
  if(path.includes('view=community')){await gate;return {ok:true,json:async()=>({total:1,items:[{id:'c',title:'Old Community',kind:'prompt',summary:'old',updated:'2026-11-13T00:00:00Z'}]})};}
  return {ok:true,json:async()=>({total:1,items:[{id:'m',title:'New Mine',kind:'router',summary:'new',updated:'2026-11-13T00:00:00Z'}]})};
 };
 try{
  initSkills();document.querySelector('[data-page=skills]').dispatchEvent(new Event('click'));await tick();
  document.querySelector('[data-skills-view=mine]').click();release();for(let i=0;i<8;i++)await tick();
  const host=document.querySelector('#skills-view');
  assert.match(host.textContent,/New Mine/);assert.doesNotMatch(host.textContent,/Old Community/);
  assert.equal(paths.filter(path=>path.includes('view=mine')).length,1);
  assert.equal(host.querySelector('[data-skills-view=mine]').getAttribute('aria-selected'),'true');
 }finally{
  if(before===undefined)delete globalThis.document;else globalThis.document=before;
  delete globalThis.fixtureFetch;
 }
});
