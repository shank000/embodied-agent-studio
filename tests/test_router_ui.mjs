import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createRouterEditor,isDeepSeekTarget,routerConfigError,routerPreset,routerProbabilities} from '../src/model_router.js';
import {routerSummaryMarkup,traceMarkup,renderExecutionTrace} from '../src/execution_trace.js';

test('router editor supports preset, independent API fields, arbitrary weights, remove, and safe reload',()=>{
  const {document,Event}=dom(),root=document.querySelector('main'),editor=createRouterEditor(root);
  editor.load();assert.equal(editor.read().enabled,false);
  assert.deepEqual(editor.read().targets.map(t=>t.weight),[80,20]);
  root.querySelector('[data-router=enabled]').checked=true;
  root.dispatchEvent(new Event('change'));
  const cards=root.querySelectorAll('.router-targets > .router-target');
  cards[0].querySelector('[data-field=base_url]').value='https://qwen.example/v1';
  cards[0].querySelector('[data-field=api_key]').value='test-secret';
  cards[0].querySelector('[data-field=weight]').value='3';cards[1].querySelector('[data-field=weight]').value='7';
  let config=editor.read();assert.deepEqual(routerProbabilities(config.targets),[.3,.7]);
  assert.equal(routerConfigError(config,'workbench','action'),'');
  assert.match(routerConfigError(config,'codex_cli','action'),/路由支持工作台的受限动作决策/);
  assert.equal(routerConfigError(config,'uni_robot_agent','autonomous'),'');
  assert.equal(routerConfigError({...config,targets:config.targets.map(t=>({...t,provider:'openai'}))},'uni_robot_agent','autonomous'),'');
  assert.match(routerConfigError({...config,targets:config.targets.map((t,i)=>({...t,provider:i?'anthropic':'openai'}))},'uni_robot_agent','autonomous'),/Claude Messages/);
  assert.equal(config.targets[0].api_key,'test-secret');
  editor.load({...config,targets:config.targets.map(({api_key,...target})=>({...target,has_api_key:true}))});
  assert.equal(editor.read().targets[0].api_key,'');
  assert.match(root.querySelector('[data-field=api_key]').placeholder,/留空保留/);
  root.querySelector('[data-router=add]').click();assert.equal(editor.read().targets.length,3);
  root.querySelector('.router-target:last-child [data-remove]').click();assert.equal(editor.read().targets.length,2);
});

test('router editor validates active targets and renders the result inside the Router panel',async()=>{
  const {document}=dom('<main></main>'),root=document.querySelector('main');
  let seen=null;
  const editor=createRouterEditor(root,()=>{},async config=>{
    seen=config;
    return {ok:false,summary:'1 项验证失败。',checks:[{
      kind:'model',label:'qwen',model:'Qwen3.8-Flash-Next',status:'error',
      message:'鉴权失败（HTTP 401）',http_status:401,elapsed_ms:12.5}]};
  });
  editor.load({...routerPreset(),enabled:true,targets:[{
    id:'qwen',weight:1,provider:'compatible',model:'Qwen3.8-Flash-Next',
    base_url:'https://qwen.example/v1'}]});
  root.querySelector('[data-field=api_key]').value='fixture-key';
  assert.equal(root.querySelector('[data-router=validate]').disabled,false);
  await editor.validate();
  assert.equal(seen.targets[0].api_key,'fixture-key');
  const output=root.querySelector('[data-router=validation]');
  assert.equal(output.hidden,false);
  assert.match(output.textContent,/1 项连接未通过/);
  assert.match(output.textContent,/qwen · Qwen3\.8-Flash-Next/);
  assert.match(output.textContent,/鉴权失败/);
});

test('partial price is rejected instead of silently turning unknown fees into zero',()=>{
  const {document}=dom(),editor=createRouterEditor(document.querySelector('main'));editor.load(routerPreset());
  document.querySelector('[data-router=enabled]').checked=true;
  const input=document.querySelector('[data-field=price_input]');input.value='0';
  assert.throws(()=>editor.read(),/来源/);
  document.querySelector('[data-router=enabled]').checked=false;
  assert.equal(editor.read().enabled,false);
  assert.equal(editor.read().targets[0].price,undefined);
  document.querySelector('[data-router=enabled]').checked=true;
  assert.throws(()=>editor.read(),/来源/);
  document.querySelector('[data-field=price_output]').value='1';document.querySelector('[data-field=price_source]').value='Published test tariff';
  assert.equal(editor.read().targets[0].price.input,0);
});

test('DeepSeek Router targets keep their thinking mode and only expose the control for DeepSeek',()=>{
  const {document,Event}=dom(),editor=createRouterEditor(document.querySelector('main'));
  editor.load({...routerPreset(),enabled:true,targets:[{
    id:'deepseek',weight:1,provider:'compatible',model:'deepseek-chat',
    base_url:'https://api.deepseek.com/v1',deepseek_thinking:'disabled'
  }]});
  let card=document.querySelector('.router-target'),control=card.querySelector('[data-field=deepseek_thinking]');
  assert.equal(isDeepSeekTarget({model:'deepseek-chat'}),true);
  assert.equal(card.querySelector('[data-field-wrap=deepseek_thinking]').hidden,false);
  assert.equal(control.value,'disabled');assert.equal(editor.read().targets[0].deepseek_thinking,'disabled');
  control.value='enabled';assert.equal(editor.read().targets[0].deepseek_thinking,'enabled');
  const qwen=card.querySelector('[data-field=model]');qwen.value='qwen3-coder';qwen.dispatchEvent(new Event('input',{bubbles:true}));
  const address=card.querySelector('[data-field=base_url]');address.value='https://dashscope.aliyuncs.com/compatible-mode/v1';address.dispatchEvent(new Event('input',{bubbles:true}));
  assert.equal(card.querySelector('[data-field-wrap=deepseek_thinking]').hidden,true);
  assert.equal(editor.read().targets[0].deepseek_thinking,'enabled');
});

test('timeline uses real timestamp positions, exposes failures and unknown tokens, filters and selects',()=>{
  const {document}=dom(),root=document.querySelector('main');
  const trace={duration_s:10,phase_timing_available:true,semantics:'actual requests',spans:[
    {id:'one',call_id:'one',lane:'model',round:1,label:'long-<model>',start_s:0,end_s:4,duration_s:4,status:'error',error:'<timeout>',input_tokens:null},
    {id:'two',lane:'environment',round:2,label:'move_tcp',start_s:5,end_s:7,duration_s:2,status:'complete'}]};
  renderExecutionTrace(root,{execution_trace:trace});
  assert.equal(root.querySelector('[data-span=one]').style.width,'40%');assert.doesNotMatch(traceMarkup(trace),/<model>|style=/);
  root.querySelector('[data-span=one]').click();assert.match(root.querySelector('.trace-detail').textContent,/未知/);
  assert.match(root.querySelector('.trace-detail').textContent,/timeout/);
  const select=root.querySelector('.trace-round');select.value='2';select.onchange();
  assert.equal(root.querySelectorAll('[data-span]').length,1);assert.equal(root.querySelector('[data-span]').dataset.span,'two');
  renderExecutionTrace(root,{execution_trace:trace});assert.equal(root.querySelector('.trace-round').value,'2');
});

test('router summary separates probability, observed ratio, missing cost and auxiliary calls',()=>{
  const html=routerSummaryMarkup({enabled:true,calls:10,seeds:[5],auxiliary_calls:1,targets:[{model:'Qwen',target_id:'q',calls:7,fraction:.7,probabilities:[.8],completed:6,failed:1,cancelled:0,usage_missing_calls:1,input_tokens:null,output_tokens:600,inference_s:12,cost:{amount_usd:null,known_amount_usd:.2}}]});
  for(const expected of ['80.0%','70.0%','不完整','未知','辅助请求 1'])assert.ok(html.includes(expected));
});

test('timeline displays subscription reference costs and uncertain price ranges honestly',()=>{
  const {document}=dom(),root=document.querySelector('main');
  const show=cost=>{renderExecutionTrace(root,{execution_trace:{duration_s:1,spans:[
    {id:'call',call_id:'call',lane:'model',round:1,label:'Codex',start_s:0,end_s:1,duration_s:1,status:'complete',cost}
  ]}});root.querySelector('[data-span=call]').click();return root.querySelector('.trace-detail').textContent;};
  assert.match(show({has_reference:true,reference_amount_usd:.16006}),/API 等价参考（非订阅扣费） \$0.160060/);
  assert.match(show({has_reference:true,reference_amount_usd:0}),/\$0.000000/);
  assert.match(show({amount_min_usd:.1,amount_max_usd:.2}),/\$0.100000 ～ \$0.200000/);
  assert.match(show({known_amount_usd:.2}),/不完整/);
  assert.match(show(null),/未完整估算/);
});

test('the first autonomous model request is initial planning rather than a fictitious round zero',()=>{
  const {document}=dom(),root=document.querySelector('main');
  const trace={duration_s:1,spans:[{id:'first',call_id:'first',lane:'model',round:0,label:'model',start_s:0,end_s:1,duration_s:1,status:'complete'}]};
  renderExecutionTrace(root,{execution_trace:trace});root.querySelector('[data-span=first]').click();
  assert.match(root.querySelector('.trace-detail').textContent,/初始规划/);
  assert.doesNotMatch(traceMarkup(trace),/第 0 轮/);
});

test('tool correlation IDs remain exact and accessible without crowding the detail summary',()=>{
  const {document}=dom(),root=document.querySelector('main'),id='phase:1:phase:2';
  renderExecutionTrace(root,{execution_trace:{duration_s:1,spans:[{id,lane:'tool',round:1,label:'move_tcp',start_s:0,end_s:1,duration_s:1,status:'complete'}]}});
  root.querySelector('[data-span]').click();const details=root.querySelector('.trace-identifiers');
  assert.equal(details.querySelector('summary').textContent,'关联标识');assert.equal(details.querySelector('p').textContent,id);assert.equal(details.hasAttribute('open'),false);
  assert.equal(root.querySelector('[data-span]').dataset.span,id);
});
