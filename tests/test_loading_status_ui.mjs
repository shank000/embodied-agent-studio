import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createLoadingStatus} from '../src/loading_status.js';
function setup() {
  const {document}=dom('<section id="region" hidden></section><p id="status"></p>');
  const region=document.querySelector('#region'),node=document.querySelector('#status');
  return {region,node,status:createLoadingStatus(node,{region})};
}
test('unknown request progress has no invented value, percentage or timer',()=>{
  const {status,node,region}=setup();
  const wait=status.begin('正在读取目录…');
  assert.equal(node.hidden,false);assert.equal(region.hidden,true);
  assert.equal(region.getAttribute('aria-busy'),'true');
  const progress=node.querySelector('progress');
  for(const attr of ['value','max','aria-valuenow'])assert.equal(progress.hasAttribute(attr),false);
  assert.match(progress.getAttribute('aria-label'),/未知/);
  assert.equal(node.textContent,'正在读取目录…');assert.doesNotMatch(node.textContent,/%/);
  wait.update('正在读取作业记录…');assert.match(node.textContent,/作业记录/);
  wait.finish();assert.equal(node.hidden,true);assert.equal(region.hasAttribute('aria-busy'),false);
});
test('completion from an older request cannot clear or overwrite a newer wait',()=>{
  const {status,node,region}=setup(),first=status.begin('first'),second=status.begin('second');
  first.update('stale');first.finish();assert.equal(node.textContent,'second');
  assert.equal(region.getAttribute('aria-busy'),'true');
  second.finish();first.update('late');assert.equal(node.hidden,true);assert.equal(node.textContent,'');
  assert.equal(region.hasAttribute('aria-busy'),false);
});
test('success, failure and cancellation cleanup never imply server job completion',async()=>{
  for(const outcome of ['success','error','cancel']){
    const {status,node,region}=setup(),wait=status.begin('wait');
    try{if(outcome!=='success')throw Object.assign(Error(outcome),{name:outcome==='cancel'?'AbortError':'Error'});}
    catch{}finally{wait.finish();}
    assert.equal(node.hidden,true);assert.equal(node.children.length,0);
    assert.equal(region.hasAttribute('aria-busy'),false);assert.equal(node.textContent,'');
  }
});
test('dismissed and repeated waits retain hidden panels and invalidate late updates',()=>{
  const {status,node,region}=setup(),old=status.begin('old');
  status.clear();old.update('late');old.finish();
  assert.equal(node.hidden,true);assert.equal(node.textContent,'');
  const current=status.begin('new');old.finish();assert.equal(node.textContent,'new');
  current.finish();current.finish();assert.equal(node.hidden,true);assert.equal(region.hidden,true);
});
