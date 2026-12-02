import assert from 'node:assert/strict';
import test from 'node:test';
import {dom} from './dom_fixture.mjs';
import {installCurrencyDisplay,referenceExchangeRate} from '../src/currency_display.js';
import {attachLabPriceContext, callCostSummary, renderLabCostMetric} from '../src/lab_costs.js';
import {statisticsCost} from '../src/lab_statistics.js';

const endpoint='https://dashscope.aliyuncs.com/compatible-mode/v1';
const agent={model:'qwen4-max',base_url:endpoint};
const job={attempts:[{method_id:'m1',run_id:'this-run'}],frozen_plan:{methods:{m1:{recipe:{mode:'agent',agent}}}}};
const call={call_id:'a',model:'qwen4-max',usage_scope:'request',status:'complete',
  protocol:'responses',upstream_protocol:'chat_completions',upstream_endpoint:'chat/completions',
  pricing:{model:'qwen4-max',provider:'qwen',billing_kind:'api',status:'unavailable'},
  cost:{known_amount_usd:0,known_amount_available:false},
  usage:{input_tokens:33669,output_tokens:57,input_tokens_details:{cached_tokens:33280}}};
const sum=(calls,owner=job,run='this-run')=>callCostSummary(attachLabPriceContext({run_id:run,preparation_calls:calls},owner,run));
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-10,`${a} != ${b}`);

test('matches a frozen method and the actual per-request vendor, region, tier and model',()=>{
  const valid=sum([call]);
  assert.equal(valid.official.calls,1); near(valid.official.cnyLow,.02224);
  for(const changed of [{model:'qwen4-max-other'},{upstream_endpoint:'batches'},{service_tier:'priority'},
    {pricing:{...call.pricing,region:'singapore'}},{routing:{resolved_model:'another-model'}},
    {usage:{...call.usage,input_tokens_details:{cached_tokens:40000}}}]){
    assert.equal(sum([{...call,...changed}]).official.calls,0);
  }
  assert.equal(sum([call],job,'other-run').official.calls,0);
  const custom=structuredClone(job);custom.frozen_plan.methods.m1.recipe.agent.base_url='https://cn-beijing.example.invalid/v1';
  assert.equal(sum([call],custom).official.calls,0);
  const router=structuredClone(job);router.frozen_plan.methods.m1.recipe.agent.router={enabled:true,
    targets:[{id:'local',model:'qwen4-max',base_url:'https://other.test/v1'},{id:'bj',...agent}]};
  assert.equal(sum([call],router).official.calls,0);
  assert.equal(sum([{...call,probability_router:{target_id:'bj'}}],router).official.calls,1);
  assert.equal(sum([{...call,probability_router:{target_id:'local'}}],router).official.calls,0);
});

test('keeps legacy synthesized zeros as bounds and prefers reported costs and upstream counters',()=>{
  const zero={...call,usage:{input_tokens:100000,output_tokens:1000,input_tokens_details:{cached_tokens:0}}};
  const fallback=sum([zero]).official; assert.equal(fallback.bounded,1);near(fallback.cnyLow,.08);near(fallback.cnyHigh,1.03);
  const genuine=sum([{...zero,usage_source:'upstream'}]).official;assert.equal(genuine.bounded,0);near(genuine.cnyLow,1.03);
  const stored=sum([{...call,cost:{known_amount_available:true,known_amount_usd:.9}}]);
  assert.equal(stored.official.calls,0);assert.equal(stored.amount,.9);
  assert.equal(sum([{...call,status:'running',usage:null,cost:null}]).pending,1);
  const written={...zero,usage_source:'upstream',usage:{...zero.usage,input_tokens_details:{cached_tokens:5000,
    cache_write_tokens:2000,cache_write_tokens_details:{ttl_5m_tokens:1000,ttl_1h_tokens:1000}}}};
  near(sum([written]).official.cnyLow,.995);
  assert.equal(sum([{...written,usage:{...written.usage,input_tokens_details:{cached_tokens:5000,cache_write_tokens:2000}}}]).official.calls,0);
});

test('Chinese prices use the official yuan tariff, with both ends of the legacy uncertainty range',async()=>{
  const {document,window}=dom('<main><div data-currency-controls="cost"></div><strong></strong><small></small></main>');
  window.localStorage={getItem:()=>null,setItem(){}};
  const page=document.querySelector('main'),value=page.querySelector('strong'),note=page.querySelector('small');
  const zero={...call,usage:{input_tokens:100000,output_tokens:1000,input_tokens_details:{cached_tokens:0}}};
  renderLabCostMetric(value,note,sum([zero]));const stop=installCurrencyDisplay(document);
  assert.match(value.textContent,/USD 0\.01134 – 0\.14554/);
  document.querySelector('[data-currency=CNY]').click(); await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(value.textContent,'≈ ¥ 0.08 – 1.03'); assert.match(note.textContent,/缓存读数待核/);
  renderLabCostMetric(value,note,sum([{...call,status:'running',usage:null,cost:null}]));
  await new Promise(resolve=>setTimeout(resolve,0));assert.equal(value.textContent,'等待用量返回');
  assert.equal(value.dataset.currencyAmount,undefined);stop();
});

test('running statistics retain the native Beijing yuan subtotal just as the task card does',async()=>{
  const priced=sum([{...call,usage:{input_tokens:80,output_tokens:20,input_tokens_details:{cached_tokens:20}}}]);
  const snapshot={jobId:'job',runs:{r:{summary:priced}}};
  const stats=statisticsCost([{run_id:'r',status:'running',cost:{status:'complete',amount_usd:0}}],snapshot);
  near(stats.display.money.cnyLow,.00121);
  const {document,window}=dom('<main><div data-currency-controls="stats"></div><strong></strong><small></small></main>');
  window.localStorage={getItem:()=>null,setItem(){}};
  renderLabCostMetric(document.querySelector('strong'),document.querySelector('small'),stats.display);
  const stop=installCurrencyDisplay(document);document.querySelector('[data-currency=CNY]').click();
  assert.equal(document.querySelector('strong').textContent,'≈ ¥ 0.00121');stop();
});

test('native yuan, provider charges, bounds and two types of references stay separate across executions',()=>{
  const priceUrl='https://platform.kimi.com/docs/pricing/chat';
  const base={status:'complete',pricing:{source_url:priceUrl}};
  const cny={...base,call_id:'yu',cost:{status:'complete',evidence_type:'price_estimate',source_amount_cny:.75,
    known_amount_usd:0,known_amount_available:true}};
  const reported={...base,call_id:'usd',cost:{status:'complete',evidence_type:'provider_reported_charge',amount_usd:.10}};
  const ranged={...base,call_id:'peak',cost:{status:'partial',evidence_type:'price_estimate',
    amount_min_usd:.20,amount_max_usd:.35}};
  const refs=[{...base,call_id:'proxy',cost:{has_reference:true,evidence_type:'public_model_reference',source_reference_amount_cny:6}},
   {...base,call_id:'sub',cost:{has_reference:true,evidence_type:'subscription_reference',reference_amount_usd:2}}];
  const a=callCostSummary({session_calls:[cny,reported,ranged,...refs]});
  assert.equal(a.reported,1);assert.equal(a.ranged,1);assert.equal(a.referenceCalls,2);assert.equal(a.modelReferences,1);
  near(a.money.usdLow,.3);near(a.money.usdHigh,.45);near(a.money.cnyLow,.75);near(a.money.convertCnyHigh,.75);
  near(a.referenceMoney.cnyLow,6);near(a.referenceMoney.usdLow,2);
  const stats=statisticsCost([{run_id:'r',status:'running'}],{runs:{r:{summary:a}}});
  near(stats.amount,.3+.75/referenceExchangeRate.rate);
  near(stats.display.money.convertUsdHigh,.45);
  const refSummary=callCostSummary({session_calls:refs});
  const {document}=dom(),v=document.createElement('strong'),n=document.createElement('small');
  renderLabCostMetric(v,n,refSummary);assert.match(n.textContent,/同型号公开价参考/);assert.match(n.textContent,/订阅等价参考/);
  assert.equal(n.querySelector('a').getAttribute('href'),priceUrl);
  const unsafe=callCostSummary({session_calls:[{...reported,pricing:{source_url:'https://openrouter.ai.invalid/price'}}]});
  renderLabCostMetric(v,n,unsafe);assert.equal(n.querySelector('a'),null);
});
