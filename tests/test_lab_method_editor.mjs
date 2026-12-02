import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createLabMethodEditor,createLabOfficialAdapters,labCredentialEditor,labMethodOverview} from '../src/lab_method_editor.js';
import {createPlanLibrary} from '../src/lab_plans.js';
import {documentedReasoning} from '../src/model_reasoning.js';

const label=(el,text)=>[...el.querySelectorAll('[aria-label]')].find(n=>n.getAttribute('aria-label')===text);
const button=(el,text)=>[...el.querySelectorAll('button')].find(n=>n.textContent===text);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function withDOM(fn){
 const {window,document,Event}=dom('<main></main>'),before=globalThis.document;
 globalThis.document=document;
 try{await fn(document.querySelector('main'),Event,window);}finally{globalThis.document=before;}
}

const officialQwen={model:'qwen4-max',provider:'compatible',base_url:'https://dashscope.aliyuncs.com/compatible-mode/v1'};
const sparse={model:'qwen4-max',provider:'compatible',levels:null,verified:false,message:'未获得明确的能力元数据；可保留服务默认值或手动填写推理强度。'};
test('only exact documented models on official API endpoints get reference levels; explicit service evidence wins',()=>{
 assert.deepEqual(documentedReasoning(officialQwen,sparse).levels,['low','high','xhigh']);
 assert.equal(documentedReasoning(officialQwen,sparse).defaultLevel,'high');
 const flash={...officialQwen,model:'qwen3.8-flash'};
 assert.deepEqual(documentedReasoning(flash,{...sparse,model:flash.model}).levels,['low','medium','xhigh']);
 assert.equal(documentedReasoning(flash,{...sparse,model:flash.model}).defaultLevel,'xhigh');
 for(const base_url of ['https://proxy.example/v1','https://dashscope.aliyuncs.com.evil.test/compatible-mode/v1',
      officialQwen.base_url+'-other','http://dashscope.aliyuncs.com/compatible-mode/v1',officialQwen.base_url+'?route=mock'])
  assert.equal(documentedReasoning({...officialQwen,base_url},sparse),null);
 for(const report of [{...sparse,levels:[]},{...sparse,levels:['vendor_level']},{...sparse,reasoning_supported:false},{...sparse,model:'other'},
                      ...['toggle','fixed','none'].map(reasoning_control=>({...sparse,verified:true,reasoning_control}))])
  assert.equal(documentedReasoning(officialQwen,report),null);
 assert.equal(documentedReasoning({...officialQwen,model:'qwen4-max-preview'},{...sparse,model:'qwen4-max-preview'}),null);
});

test('method capability lookup shows selectable documented levels and keeps credential errors and the saved effort',()=>withDOM(async(mount,Event)=>{
 let report=sparse;
 const subject=createLabMethodEditor({recipe:{mode:'agent',agent:{...officialQwen,reasoning:'medium',harness:'uni_robot_agent'}},onCheck:async()=>report});
 mount.append(subject.root);
 try{
  const read=async()=>{button(mount,'读取模型能力').click();await tick();};
  const row=mount.querySelector('.lab-model-connection'),effort=row.querySelector('[data-field=reasoning]');
  await read();
  assert.match(mount.querySelector('.lab-probe-result').textContent,/low \/ high \/ xhigh（默认 high）/);
  assert.ok(mount.querySelector('.lab-probe-result a').href.includes('aliyun.com'));
  assert.deepEqual([...row.querySelector('datalist').children].map(o=>o.value),['low','high','xhigh']);
  assert.equal(effort.value,'medium');assert.equal(subject.read('保留').recipe.agent.reasoning,'medium');
  const choices=mount.querySelector('[data-field=reasoning_options]');
  assert.deepEqual([...choices.querySelectorAll('option')].map(o=>o.value),['','low','high','xhigh','medium']);
  assert.equal(choices.value,'medium');assert.match(choices.textContent,/沿用当前值 · medium/);
  choices.value='xhigh';choices.dispatchEvent(new Event('change',{bubbles:true}));
  assert.equal(effort.value,'xhigh');assert.equal(subject.read('修改').recipe.agent.reasoning,'xhigh');
  assert.equal(subject.read('修改').recipe.agent.reasoning_native,true);
  assert.ok(choices.isConnected,'the active selector stays in the capability result');
  report={...sparse,message:'模型目录访问被拒绝，请检查密钥。'};
  await read();assert.match(mount.querySelector('.lab-probe-result').textContent,/访问被拒绝/);
  const model=row.querySelector('[data-field=model]');model.value='private-alias';model.dispatchEvent(new Event('input',{bubbles:true}));
  assert.equal(row.querySelector('datalist').children.length,0);assert.equal(mount.querySelector('.lab-probe-result').textContent,'');
 }finally{subject.destroy();}
}));

test('new editor freezes Hybrid review and selects independently weighted Model API routes',()=>withDOM(async(mount,Event)=>{
 const originalFetch=globalThis.fetch;
 const provider={id:'fixture-provider',provider:'compatible',name:'Fixture service',base_url:'https://route.example/v1'};
 const models=['planner-service','review-service'].map((name,index)=>{
  const id='fixture-model-'+index;
  return {id,name,model:name,provider_id:provider.id,enabled:true,
   connection_ref:{model_id:id,provider_id:provider.id,managed:true}};
 });
 globalThis.fetch=async(path,options={})=>{
  assert.equal(path,'/api/model-api/catalog');assert.equal(options.method||'GET','GET');
  return {ok:true,json:async()=>({providers:[provider],models})};
 };
 const subject=createLabMethodEditor({onCheck:()=>{throw Error('unexpected model probe');}});
 try{
  mount.append(subject.root);
  const field=k=>mount.querySelector('[data-field='+k+']');
  const change=(input,value)=>{input.value=value;input.dispatchEvent(new Event('change',{bubbles:true}));};
  assert.equal(subject.read('direct').recipe.agent.autonomy_actor_enabled,false);
  change(field('actor_mode'),'hybrid');change(field('routing'),'router');
  button(mount,'添加模型').click();
  const rows=[...mount.querySelectorAll('.lab-router-entry')];assert.equal(rows.length,2);
  await tick();
  for(const [i,row] of rows.entries()){
   const picker=row.querySelector('.catalog-model-picker select');
   assert.ok([...picker.options].some(option=>option.value===models[i].id));
   change(picker,models[i].id);row.querySelector('[data-field=weight]').value=i?'20':'80';
   assert.equal(row.querySelector('[data-field=credential]').disabled,true);
  }
  const payload=subject.read('hybrid');
  assert.equal(payload.recipe.agent.autonomy_actor_enabled,true);assert.equal(payload.recipe.agent.autonomy_actor_review,true);
  assert.equal(payload.recipe.agent.model,'planner-service');
  assert.deepEqual(payload.recipe.agent.router.targets.map(t=>[t.model,t.weight,t.catalog_ref]),
   [['planner-service',80,models[0].connection_ref],['review-service',20,models[1].connection_ref]]);
  assert.deepEqual(payload.credentials,{});
  assert.equal(mount.querySelectorAll('pre,textarea').length,0);
 }finally{subject.destroy();globalThis.fetch=originalFetch;}
}));

test('frozen legacy Router retains per-target keys without storing them in a derived recipe',()=>withDOM(async(mount,Event)=>{
 const subject=createLabMethodEditor({recipe:{mode:'agent',agent:frozenRouter()}});mount.append(subject.root);
 try{
  const rows=[...mount.querySelectorAll('.lab-router-entry')];
  for(const [i,row] of rows.entries())row.querySelector('[data-field=credential]').value='fixture-private-'+i;
  const payload=subject.read('derived legacy method');
  assert.deepEqual(payload.credentials.router_api_keys,{route1:'fixture-private-0',route2:'fixture-private-1'});
  assert.doesNotMatch(JSON.stringify(payload.recipe),/fixture-private-/);
  const model=rows[0].querySelector('[data-field=model]');
  model.value='new-routing-model';model.dispatchEvent(new Event('change',{bubbles:true}));
  assert.equal(rows[0].querySelector('[data-field=credential]').value,'');
 }finally{subject.destroy();}
}));

// Public fields from a frozen RoboDojo plan. Use test-only identifiers for
// the targets and synthetic values when exercising optional prices and pins.
function frozenRouter(){
 const target=(id,model,url,weight,reasoning)=>({
  id,model,base_url:url,weight,reasoning,provider:'compatible',
  timeout_s:600,max_output_tokens:65536,deepseek_thinking:'enabled',price:null
 });
 return {
  provider:'codex',model:'gpt-6-astra',base_url:'https://api.openai.com/v1',timeout_s:600,
  reasoning:'medium',reasoning_native:true,deepseek_thinking:'enabled',max_output_tokens:16384,
  harness:'uni_robot_agent',harness_mode:'autonomous',autonomy_actor_enabled:true,
  autonomy_actor_model:'robodojo-pi05-community',autonomy_actor_binding:'robodojo_x5_joint',
  autonomy_actor_device:'cuda',autonomy_actor_review:true,autonomy_actor_checkpoint_sha256:'',autonomy_actor_url:'',
  autonomy_policy_kind:null,autonomy_tools:[],harness_url:'',forward_model_key:false,
  router:{enabled:true,seed:null,targets:[
   target('route1','qwen3.8-flash','https://dashscope.aliyuncs.com/compatible-mode/v1',80,'xhigh'),
   target('route2','deepseek-flash','https://api.deepseek.com',20,'max')]}
 };
}

test('duplicate Router model names apply choices only to the identified active route, with ordered legacy fallback',()=>withDOM(async(mount,Event)=>{
 const agent=frozenRouter(),[one,two]=agent.router.targets;
 one.model=two.model='same-model';one.reasoning='old-low';two.reasoning='old-high';
 const disabled={...one,id:'off',weight:0};agent.router.targets.splice(1,0,disabled);
 const info={model:'same-model',provider:'compatible',source:'service_metadata',verified:true};
 let report={models:[{...info,target_id:two.id,levels:['target-two']},{...info,target_id:one.id,levels:['target-one']}]};
 const operations=[];
 const subject=createLabMethodEditor({recipe:{mode:'agent',agent},onCheck:async(action,payload)=>{
  operations.push(action);assert.deepEqual(payload.recipe.agent.router.targets.filter(x=>x.weight>0).map(x=>x.id),[one.id,two.id]);return report;
 }});
 mount.append(subject.root);
 try{
  const read=async()=>{button(mount,'读取模型能力').click();await tick();};
  const rows=()=>[...mount.querySelectorAll('.lab-probe-result p')];
  const chosen=(row,value)=>{const select=row.querySelector('select');select.value=value;select.dispatchEvent(new Event('change',{bubbles:true}));};
  assert.deepEqual(operations,[]);await read();
  assert.deepEqual(rows().map(row=>row.querySelector('strong').textContent),['模型 3 · same-model','模型 1 · same-model']);
  chosen(rows()[0],'target-two');chosen(rows()[1],'target-one');
  assert.deepEqual(subject.read('可复现').recipe.agent.router.targets.map(x=>x.reasoning),['target-one','old-low','target-two']);
  assert.deepEqual(operations,['capabilities']);
  report={models:[{...info,levels:['legacy-one']},{...info,levels:['legacy-two']}]};await read();
  chosen(rows()[1],'legacy-two');assert.equal(subject.read('顺序').recipe.agent.router.targets[2].reasoning,'legacy-two');
  report={models:[{...info,target_id:'unrelated',levels:['wrong']},{...info,target_id:two.id,model:'other',levels:['wrong']}]};
  await read();assert.equal(mount.querySelectorAll('.lab-probe-result select').length,0);
  assert.match(mount.querySelector('.lab-probe-result').textContent,/未能匹配.*不一致/);
 }finally{subject.destroy();}
}));

test('unknown provider, fixed reasoning and a thinking switch expose only published choices; manual edits remain available',()=>withDOM(async(mount,Event)=>{
 const agent={...officialQwen,model:'new-service-model',base_url:'https://new-provider.example/v1',reasoning:'original',harness:'uni_robot_agent'};
 let report;
 const editor=createLabMethodEditor({recipe:{mode:'agent',agent},onCheck:async()=>report});mount.append(editor.root);
 try{
  for(const [kind,more,expected] of [
   ['toggle',{thinking_modes:['enabled','disabled']},/开启 \/ 关闭/],
   ['fixed',{},/固定/],['none',{},/没有可选/],['unlisted',{},/未公布/]
  ]){
   report={provider:agent.provider,model:agent.model,levels:null,reasoning_control:kind,...more};
   button(mount,'读取模型能力').click();await tick();
   const result=mount.querySelector('.lab-probe-result');
   assert.equal(result.querySelector('select'),null);assert.match(result.textContent,expected);
   assert.equal(editor.read('原值').recipe.agent.reasoning,'original');
  }
  const manual=mount.querySelector('[data-field=reasoning]');manual.value='service-custom';manual.dispatchEvent(new Event('input',{bubbles:true}));
  assert.equal(editor.read('手动').recipe.agent.reasoning,'service-custom');
  report={provider:agent.provider,model:agent.model,levels:['vendor-fast','vendor-deep'],verified:true,source:'service_metadata'};
  button(mount,'读取模型能力').click();await tick();
  const result=mount.querySelector('.lab-probe-result');
  assert.match(result.textContent,/当前服务元数据/);const select=result.querySelector('select');assert.equal(select.value,'service-custom');
  select.value='';select.dispatchEvent(new Event('change',{bubbles:true}));assert.equal(editor.read('默认').recipe.agent.reasoning,null);
 }finally{editor.destroy();}
}));

test('deriving a frozen Router+Hybrid plan preserves its direct settings, actor, gate, weights and request limits',()=>withDOM(async mount=>{
 for(const variant of ['recorded','explicit overrides']){
  const agent=frozenRouter();
  if(variant==='explicit overrides'){
   agent.router.seed=0;
   agent.max_rounds=91;agent.autonomy_timeout_s=4700;agent.uni_context={keep_recent_blocks:6};
   agent.reasoning_native=false;agent.autonomy_actor_checkpoint_sha256='ab'.repeat(32);
   agent.router.targets[0].price={input:2,output:8,cached_input:.5,source:'explicit test tariff'};
   agent.router.targets[0].timeout_s=170;agent.router.targets[1].timeout_s=341;
   agent.router.targets[1].max_output_tokens=8192;
  }
  const original={name:'原始方法',mode:'agent',agent},before=structuredClone(original);
  const editor=createLabMethodEditor({recipe:original,sourceId:'saved-method'});
  mount.replaceChildren(editor.root);
  try{
   const {recipe,credentials}=editor.read('派生方法');
   assert.deepEqual(recipe.agent,agent,variant);
   assert.equal(recipe.parent_id,'saved-method');assert.deepEqual(credentials,{});
   assert.deepEqual(original,before);
   const overview=labMethodOverview(recipe).textContent;
   assert.match(overview,/robodojo-pi05-community/);assert.match(overview,/按请求路由策略选择复核模型/);
  }finally{editor.destroy();}
 }
}));

test('editing one target changes its own limits and clears a configured tariff only when its billed model changes',()=>withDOM(async(mount,Event)=>{
 const agent=frozenRouter(),target=agent.router.targets[1];
 target.price={input:8,output:24,cached_input:1,source:'explicit test tariff'};
 const editor=createLabMethodEditor({recipe:{mode:'agent',agent}});
 mount.append(editor.root);
 try{
  const row=mount.querySelectorAll('.lab-router-entry')[1];
  const newValue=(key,value)=>{const field=row.querySelector('[data-field="'+key+'"]');field.value=value;field.dispatchEvent(new Event('input',{bubbles:true}));};
  newValue('weight','25');newValue('timeout_s','120');
  let result=editor.read('改参数').recipe.agent;
  assert.deepEqual(result.router.targets[0],agent.router.targets[0]);
  assert.deepEqual(result.router.targets[1],{...target,weight:25,timeout_s:120});
  assert.equal(result.timeout_s,600);
  newValue('model','different-billed-model');
  result=editor.read('改目标').recipe.agent;
  assert.equal(result.router.targets[1].price,null);
  assert.equal(target.price.input,8);
 }finally{editor.destroy();}
}));

test('reviewer uses all positive-weight gateway protocols and ignores dormant targets with no address',()=>withDOM(async()=>{
 const read=agent=>{
  const editor=createLabMethodEditor({recipe:{mode:'agent',agent}});
  try{return editor.read('复核').recipe.agent;}finally{editor.destroy();}
 };
 const sample=frozenRouter();
 const [,second]=sample.router.targets;
 second.provider='anthropic';
 assert.throws(()=>read(sample),/不能混合/);
 sample.autonomy_actor_review=false;
 assert.throws(()=>read(sample),/不能混合/);
 const first=sample.router.targets[0];
 first.provider='anthropic';
 assert.equal(read(sample).autonomy_actor_review,false);
 sample.autonomy_actor_review=true;
 assert.throws(()=>read(sample),/动作复核需要/);
 first.provider='openai';second.weight=0;second.base_url='';
 const accepted=read(sample);
 assert.equal(accepted.autonomy_actor_review,true);
 assert.equal(accepted.router.targets[1].base_url,'');
 second.provider='compatible';second.weight=20;second.base_url='https://second.example/v1';
 assert.equal(read(sample).router.enabled,true);
}));

test('direct reviewer and disabled router keep their distinct settings',()=>withDOM(async()=>{
 for(const provider of ['openai','compatible','codex','anthropic','custom']){
  const agent=frozenRouter();agent.router.enabled=false;agent.router.seed=42;agent.provider=provider;
  const editor=createLabMethodEditor({recipe:{mode:'agent',agent}});
  try{
   if(provider==='openai'||provider==='compatible'){
    const saved=editor.read('直连').recipe.agent;
    assert.deepEqual(saved.router,agent.router);
    assert.match(labMethodOverview({mode:'agent',agent:saved}).textContent,/执行前复核gpt-6-astra/);
   }else assert.throws(()=>editor.read('直连'),provider==='custom'?/协议与当前执行框架不匹配/:/动作复核需要/);
  }finally{editor.destroy();}
 }
}));

test('official adapters are per selected method and engine and retain their validated draft',()=>withDOM(async(mount)=>{
 const adapter=createLabOfficialAdapters(mount,()=>{}),items=[{id:'one',name:'方法一'},{id:'two',name:'方法二'}];
 adapter.refresh(items,'robodojo');button(mount,'添加适配声明').click();
 label(mount,'官方策略名称').value='lab_policy';label(mount,'适配说明').value='接收 RGB 观察、输出关节动作';label(mount,'动作类型').value='joint';
 assert.deepEqual(adapter.read(['one','two'],'robodojo'),{one:{policy_name:'lab_policy',policy_host:'127.0.0.1',policy_port:9999,action_type:'joint',declaration:'接收 RGB 观察、输出关节动作'}});
 adapter.refresh(items,'omnigibson');assert.deepEqual(adapter.read(['one'],'omnigibson'),{});
 adapter.refresh([items[1]],'robodojo');assert.deepEqual(adapter.read(['two'],'robodojo'),{});
 adapter.refresh(items,'robodojo');label(mount,'服务端口').value='70000';assert.throws(()=>adapter.read(['one'],'robodojo'),/端口/);
 button(mount,'移除').click();assert.deepEqual(adapter.read(['one'],'robodojo'),{});
}));

test('historical saved plan exposes in-place key binding and retains selection',()=>withDOM(async(mount)=>{
 const root=document.createElement('section'),start=document.createElement('button');mount.append(root);
 const id='method-'+'a'.repeat(24),pid='plan-'+'b'.repeat(32);
 const method={id,recipe:{name:'旧方法',mode:'agent',agent:{provider:'compatible',model:'qwen'}}};
 const plan={id:pid,method,spec:{backend:'mujoco',method_id:id,robot:'panda',tasks:['stack'],seeds:[42]},attempts:[{method_id:id,supported:true}],selected_count:1};
 let captured,credentials,selected;
 const lib=createPlanLibrary({root,startButton:start,loadList:async()=>[plan],loadPlan:async()=>plan,onSelect:v=>{selected=v;},onCreate:()=>{},manageCredentials:async(mid,planId)=>{
  captured=[mid,planId];const view=labCredentialEditor(method,async values=>{credentials=values;});view.open=true;return view;
 }});
 await lib.select(pid);button(root,'旧方法').click();await tick();
 assert.deepEqual(captured,[id,pid]);const key=root.querySelector('input[type=password]');key.value='bound-only-here';
 button(root,'更新密钥').click();await tick();assert.deepEqual(credentials,{agent_api_key:'bound-only-here'});
 assert.equal(key.value,'');assert.equal(selected.id,pid);
}));

