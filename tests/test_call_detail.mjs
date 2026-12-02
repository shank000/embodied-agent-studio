import test from 'node:test';
import assert from 'node:assert/strict';
import './browser_modules.mjs';
import {dom} from './dom_fixture.mjs';
const {resultCallMarkup}=await import('../src/research.js');
function render(row){return dom('<details class="result-call">'+resultCallMarkup(row)+'</details>').document;}
test('call overview translates protocol settings and collapses absent output to one concise note',()=>{
  const doc=render({model:'qwen-test',provider:'compatible',phase:'agent',status:'complete',harness_mode:'autonomous',reasoning_effort:'provider_default',input_tokens:12764,output_tokens:104,reasoning_tokens:38,inference_s:2.49});
  assert.match(doc.querySelector('summary').textContent,/qwen-test.*会话模型请求/);
  assert.match(doc.querySelector('.call-meta').textContent,/兼容接口.*服务默认/);
  assert.doesNotMatch(doc.body.textContent,/provider_default/);assert.equal(doc.querySelectorAll('pre').length,0);
  assert.match(doc.querySelector('.call-empty-output').textContent,/未返回公开输出、推理摘要/);
  assert.deepEqual([...doc.querySelectorAll('.call-usage-metrics dd')].map(node=>node.textContent),['12,764','104','38']);
});
test('outputs and price provenance remain inspectable, escaped and separate from overview metrics',()=>{
  const doc=render({model:'<img src=x>',public_text:'<script>text</script>',reasoning:{availability:'returned',source:'provider_public_summary',text:'A < B'},status:'complete',cost:{status:'complete',amount_usd:.00148206,basis:'current_price_estimate',pricing:{source_url:'https://example.org/prices',updated_at:'2026-11-13'},warnings:['exact <warning>']}});
  assert.equal(doc.querySelectorAll('script,img').length,0);assert.equal(doc.querySelector('[data-call-section=output] pre').textContent,'<script>text</script>');
  assert.equal(doc.querySelector('[data-call-section=reasoning] pre').textContent,'A < B');
  assert.equal(doc.querySelector('[data-currency-amount]').dataset.currencyAmount,'0.00148206');
  assert.equal(doc.querySelector('[data-currency-amount]').closest('details'),doc.querySelector('.result-call'),'price remains in overview');
  const pricing=doc.querySelector('[data-call-section=pricing]');assert.match(pricing.textContent,/按当前可用价格补算/);assert.match(pricing.textContent,/exact <warning>/);assert.equal(pricing.querySelector('a').href,'https://example.org/prices');
});
test('unknown usage is not zero and session timing is not relabeled as model latency',()=>{
  const doc=render({usage_scope:'harness_session',round:0,inference_s:null,input_tokens:0,output_tokens:null,cost:{status:'unavailable'}});
  assert.match(doc.querySelector('summary').textContent,/Harness 会话汇总.*未返回/);assert.doesNotMatch(doc.body.textContent,/第 0 轮|USD 0\.00/);
  assert.deepEqual([...doc.querySelectorAll('.call-usage-metrics dd')].map(node=>node.textContent),['0','—','—']);
});
