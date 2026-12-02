import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {installRouterCapabilities} from '../src/router_capabilities.js';
import {connectionOutcome,verifiedModelText} from '../src/model_diagnostics.js';
import {reasoningSourceLink} from '../src/model_reasoning.js';

const finish = () => new Promise(resolve => setImmediate(resolve));
function fixture(fetch) {
  const {document,Event} = dom('<main><div id="buttons"></div><div id="targets"></div></main>');
  const root = document.querySelector('main'), targets = root.querySelector('#targets');
  for (const id of ['alpha','beta','off']) {
    const row = document.createElement('section');
    row.dataset.id = id;
    row.innerHTML = '<input data-field="model" value="local-alias"><input data-field="provider" value="compatible">' +
      '<input data-field="weight"><input data-field="base_url" value="https://proxy.invalid/v1"><input data-field="reasoning">';
    row.querySelector('[data-field=weight]').value = id === 'off' ? '0':'1';
    row.querySelector('[data-field=reasoning]').value = 'saved';
    targets.append(row);
  }
  installRouterCapabilities(root, root.querySelector('#buttons'), targets, fetch);
  return {root, Event,targets};
}
test('Router chooses a tier for the right target, even when both targets have the same model alias',async()=>{
  const {root,Event,targets} = fixture(async()=>({models:[
    {target_id:'beta',levels:['medium','high'],default_level:'medium'},
    {target_id:'alpha',levels:['low'],default_level:'low'}]}));
  root.querySelector('button').click();
  await finish();
  const selectors = [...root.querySelectorAll('.router-reasoning-results select')];
  assert.equal(selectors.length,2);
  assert.deepEqual([...root.querySelectorAll('.router-reasoning-results strong')].map(heading=>heading.textContent),
    ['模型 1 · local-alias','模型 2 · local-alias']);
  assert.equal(selectors[0].value,'saved');
  selectors[1].value='high';selectors[1].dispatchEvent(new Event('change',{bubbles:true}));
  assert.deepEqual([...targets.children].map(row=>row.querySelector('[data-field=reasoning]').value),['saved','high','saved']);
});
test('changing model or credentials while reading invalidates a late capability report',async()=>{
  let complete;
  const {root,Event,targets}=fixture(()=>new Promise(resolve=>complete=resolve));
  root.querySelector('button').click();
  const name=targets.querySelector('[data-field=model]');name.value='new';name.dispatchEvent(new Event('input',{bubbles:true}));
  complete({models:[{target_id:'alpha',levels:['old']}]});await finish();
  assert.equal(root.querySelector('.router-reasoning-results').hidden,true);
  assert.equal(root.querySelectorAll('select').length,0);
});
test('only a confirmed inference promotes a native login check, and documentation links have an official source',()=>{
  const login={provider:'codex',status:'ok'};
  assert.equal(connectionOutcome({checks:[login]}).status,'warning');
  assert.equal(connectionOutcome({checks:[{...login,inference_verified:true}]}).status,'ok');
  assert.equal(verifiedModelText({model:'alias',resolved_model:'release',inference_verified:true}),'实际响应模型 · release');
  assert.equal(verifiedModelText({model:'alias',resolved_model:'release',inference_verified:false}),'');
  assert.equal(reasoningSourceLink({source_url:'https://vendor.invalid/secret'}),null);
  assert.equal(reasoningSourceLink({source_url:'https://platform.claude.com/docs/en/api/models/retrieve'}).label,'官方说明 ↗');
});
