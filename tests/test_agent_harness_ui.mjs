// Public configuration handlers; no browser, model call or simulator is started.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import {createCatalogModelPicker,managedCatalogRef} from '../src/catalog_model_picker.js';
import {harnessNames,harnessModeNames,providerNames,effectiveHarness,harnessCompatibility,harnessReasoningError,harnessModeError,agentContractText} from '../src/agent_harness.js';
import {createAutonomyToolEditor,autonomyActivityMarkup} from '../src/autonomy_ui.js';
import {roundMarkup} from '../src/rounds.js';
import {createRouterEditor,routerConfigError,routerStrategyLabel} from '../src/model_router.js';
import {dom} from './dom_fixture.mjs';
import {createDiagnosticEpoch,diagnosticMessage,renderConnectionResult} from '../src/model_diagnostics.js';
import {capabilityReadNote,capabilitySettingText,documentedReasoning,reasoningSourceLink} from '../src/model_reasoning.js';

class Element {
  constructor(tag='div'){this.tagName=tag;this.children=[];this.value='';this.disabled=false;this.hidden=false;this.checked=false;this.listeners={};this.dataset={};this.classList={toggle(){}};}
  get options(){return this.children.filter(node=>node.tagName==='option');}
  set textContent(value){this.text=String(value);this.children=[];}
  get textContent(){return (this.text||'')+this.children.map(node=>node.textContent).join('');}
  append(...nodes){for(const node of nodes){this.children.push(node);node.parentElement=this;if(this.tagName==='select'&&this.children.length===1)this.value=node.value;}}
  replaceChildren(...nodes){this.children=[];this.text='';this.value='';this.append(...nodes);}
  querySelectorAll(selector){return this.children.flatMap(node=>[...(selector.split(',').includes(node.tagName)?[node]:[]),...node.querySelectorAll(selector)]);}
  remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(node=>node!==this);}
  addEventListener(type,listener){this.listeners[type]=listener;}
  setAttribute(name,value){this.attributes??={};this.attributes[name]=String(value);}
  toggleAttribute(name,force){this.attributes??={};if(force)this.attributes[name]='';else delete this.attributes[name];return force;}
  dispatchEvent(event){this.listeners[event.type]?.(event);return true;}
  showModal(){this.open=true;}
  close(){this.open=false;}
}

const defaults={provider:'openai',harness:'workbench',model:'routing-model',base_url:'https://router.example/v1',
  harness_url:'http://127.0.0.1:8020/agent',has_api_key:true,has_harness_api_key:false,
  reasoning:'high',max_rounds:10,timeout_s:120,max_output_tokens:16384};

function setup(config={},capability={levels:['low','high'],source:'service_metadata'},agentState={}){
  const nodes=new Map(),calls=[],toasts=[];
  const element=id=>{if(!nodes.has(id)){const node=new Element();node.ownerDocument=document;nodes.set(id,node);}return nodes.get(id);};
  const document={querySelector:selector=>element(selector.slice(1)),createElement:tag=>new Element(tag),defaultView:{Event}};
  const html=readFileSync(new URL('../index.html',import.meta.url),'utf8');
  for(const match of html.matchAll(/<(input|select|button|form|dialog|p|em)[^>]*id="([^"]+)"([^>]*)>/g)){
    const node=element(match[2]);node.tagName=match[1];node.value=match[3].match(/value="([^"]*)"/)?.[1]||'';
  }
  for(const match of html.matchAll(/<select[^>]*id="([^"]+)"[^>]*>([\s\S]*?)<\/select>/g)){
    for(const item of match[2].matchAll(/<option value="([^"]*)"[^>]*>([^<]*)<\/option>/g)){
      const option=new Element('option');option.value=item[1];option.textContent=item[2];element(match[1]).append(option);
    }
  }
  for(const id of ['config-base-url','config-api-key'])element('api-config-fields').append(element(id));
  for(const id of ['config-harness-url','config-harness-api-key','config-forward-model-key'])element('harness-http-fields').append(element(id));
  let saved=structuredClone(config);
  const api=async(path,body)=>{
    calls.push({path,body:body===undefined?undefined:structuredClone(body)});
    if(path==='model-capabilities')return structuredClone(capability);
    if(path==='test-connection')return {ok:true,summary:'模型连接验证通过。',checks:[{kind:'model',label:'fixture',status:'ok',message:'连接成功。',http_status:200,elapsed_ms:12.5}]};
    assert.equal(path,'config');
    if(body){saved={...body,autonomy_tools:(body.autonomy_tools||[]).map(tool=>{
      const old=saved.autonomy_tools?.find(previous=>previous.name===tool.name&&previous.kind===tool.kind&&previous.endpoint===tool.endpoint);
      const {api_key,...publicTool}=tool;return {...publicTool,has_api_key:!!api_key||!!old?.has_api_key};}),
      has_api_key:!!body.api_key||(body.provider===saved.provider&&body.base_url===saved.base_url&&!!saved.has_api_key),
      has_harness_api_key:body.harness==='http'&&(!!body.harness_api_key||(saved.harness==='http'&&body.harness_url===saved.harness_url&&!!saved.has_harness_api_key))};
      delete saved.api_key;delete saved.harness_api_key;}
    return structuredClone(saved);
  };
  const scope=vm.createContext({managedCatalogRef,createCatalogModelPicker:options=>createCatalogModelPicker({
      ...options,request:async path=>{assert.equal(path,'/catalog');return {models:[],providers:[]};}}),AbortSignal,capabilityReadNote,capabilitySettingText,documentedReasoning,reasoningSourceLink,createDiagnosticEpoch,diagnosticMessage,renderConnectionResult,workspaceSession:()=>null,renderLoadingProgress(){},console,URL,harnessNames,harnessModeNames,providerNames,effectiveHarness,harnessCompatibility,harnessReasoningError,harnessModeError,createAutonomyToolEditor,state:{agent:agentState},
    routerConfigError,routerStrategyLabel,createRouterEditor:()=>createRouterEditor(dom().document.querySelector('main')),
    agentApi:api,toast:value=>toasts.push(value),setTimeout:()=>1,clearTimeout(){},
    document});
  vm.runInContext('const $=s=>document.querySelector(s);let agentConfig=null;',scope);
  const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
  vm.runInContext(source.slice(source.indexOf('function updateConfigSummary(){'),source.indexOf("agentApi('config').then")),scope);
  const trigger=async(id,event='change')=>{await element(id).listeners[event]({preventDefault(){}});await new Promise(resolve=>setImmediate(resolve));};
  return{element,calls,toasts,trigger,open:()=>trigger('agent-settings','click'),submit:()=>trigger('agent-config-form','submit')};
}

test('native robot harnesses require autonomous mode and preserve independent model settings',async()=>{
  const ui=setup(defaults);await ui.open();
  for(const harness of ['uni_robot_agent','strands']){
    ui.element('config-harness').value=harness;await ui.trigger('config-harness');
    assert.match(ui.element('harness-compatibility').textContent,/自主工具编排/);
    ui.element('config-harness-mode').value='autonomous';await ui.trigger('config-harness-mode');
    assert.equal(ui.element('config-model').value,'routing-model');
    assert.equal(ui.element('config-base-url').value,'https://router.example/v1');
    await ui.submit();
    assert.equal(ui.calls.filter(call=>call.body&&call.path==='config').at(-1).body.harness,harness);
    ui.element('config-harness-mode').value='action';await ui.trigger('config-harness-mode');
  }
  assert.match(harnessCompatibility('strands','codex'),/独立/);
  assert.equal(harnessCompatibility('uni_robot_agent','compatible'),'');
  assert.equal(harnessCompatibility('uni_robot_agent','anthropic'),'');
});

test('uni-robot-agent saves a direct DeepSeek Chat model without enabling Router',async()=>{
  const direct={...defaults,harness:'uni_robot_agent',harness_mode:'autonomous',provider:'compatible',
    model:'deepseek-flash',base_url:'https://api.deepseek.com',deepseek_thinking:'disabled',
    max_output_tokens:24576,timeout_s:75,router:{enabled:false,seed:null,targets:[]}};
  const ui=setup(direct);await ui.open();
  assert.equal(ui.element('config-provider').value,'compatible');
  assert.equal(ui.element('config-model').value,'deepseek-flash');
  assert.equal(ui.element('config-base-url').value,'https://api.deepseek.com');
  assert.equal(ui.element('harness-compatibility').hidden,true);
  assert.equal(ui.element('apply-agent-config').disabled,false);
  ui.element('config-api-key').value='direct-model-fixture-key';
  await ui.submit();
  const sent=ui.calls.filter(call=>call.path==='config'&&call.body).at(-1).body;
  assert.equal(sent.harness,'uni_robot_agent');assert.equal(sent.harness_mode,'autonomous');
  assert.equal(sent.provider,'compatible');assert.equal(sent.model,'deepseek-flash');
  assert.equal(sent.base_url,'https://api.deepseek.com');
  assert.equal(sent.api_key,'direct-model-fixture-key');
  assert.equal(sent.deepseek_thinking,'disabled');
  assert.equal(sent.max_output_tokens,24576);assert.equal(sent.timeout_s,75);
  assert.equal(sent.router.enabled,false);
  assert.equal(ui.calls.filter(call=>call.path==='test-connection').length,0);
});

test('connection validation tests the current form without saving it',async()=>{
  const ui=setup(defaults);await ui.open();
  ui.element('config-api-key').value='fixture-key';
  await ui.trigger('validate-agent-connection','click');
  const probe=ui.calls.find(call=>call.path==='test-connection'&&call.body);
  assert.equal(probe.body.api_key,'fixture-key');
  assert.equal(probe.body.base_url,defaults.base_url);
  assert.equal(ui.calls.filter(call=>call.path==='config'&&call.body).length,0);
  assert.match(ui.element('connection-validation').textContent,/模型连接验证通过/);
  assert.match(ui.element('connection-validation').textContent,/连接成功/);
});

test('harness choices are separate from model protocols and switching preserves model connection',async()=>{
  const ui=setup(defaults);await ui.open();
  assert.deepEqual(ui.element('config-harness').options.map(node=>node.value),['','workbench','codex_cli','claude_code','dsh','uni_robot_agent','strands','http']);
  assert.equal(ui.element('config-harness').value,'workbench');
  ui.element('config-api-key').value='model-fixture-key';
  for(const harness of ['codex_cli','claude_code','dsh','http','workbench']){
    ui.element('config-harness').value=harness;await ui.trigger('config-harness');
    assert.equal(ui.element('config-model').value,'routing-model');
    assert.equal(ui.element('config-base-url').value,'https://router.example/v1');
    assert.equal(ui.element('config-api-key').value,'model-fixture-key');
    assert.equal(ui.element('harness-http-fields').hidden,harness!=='http');
    assert.equal(ui.element('config-harness-api-key').disabled,harness!=='http');
  }
});

test('repair-paused configuration keeps the execution mode fixed while model and harness remain editable',async()=>{
  const ui=setup({...defaults,harness_mode:'action'},undefined,{active:true,status:'repair_paused'});await ui.open();
  assert.equal(ui.element('config-harness-mode').disabled,true);
  assert.match(ui.element('harness-mode-help').textContent,/模式已锁定/);
  assert.match(ui.element('harness-mode-help').textContent,/先停止实验/);
  assert.equal(ui.element('config-harness').disabled,false);assert.equal(ui.element('config-model').disabled,false);
  ui.element('config-harness').value='dsh';await ui.trigger('config-harness');
  ui.element('config-model').value='replacement-model';await ui.submit();
  const sent=ui.calls.find(call=>call.path==='config'&&call.body).body;
  assert.equal(sent.harness_mode,'action');assert.equal(sent.harness,'dsh');assert.equal(sent.model,'replacement-model');
  const idle=setup({...defaults,harness_mode:'action'});await idle.open();assert.equal(idle.element('config-harness-mode').disabled,false);
});

test('Agent action descriptions match the current environment and harness mode',()=>{
  for(const mode of ['text','discrete']){
    const text=agentContractText({action_mode:mode},'action');assert.match(text,/原生命令/);assert.doesNotMatch(text,/末端位姿|IK/);
    assert.match(agentContractText({action_mode:mode},'autonomous'),/持续规划.*原生命令/);
  }
  assert.match(agentContractText({action_mode:'native',engine_id:'omnigibson'}),/整机状态.*BDDL/);
  assert.match(agentContractText({engine_id:'robocasa365'}),/12 维/);
  assert.match(agentContractText({engine_id:'robodojo'}),/不计作官方完整评测/);
  assert.match(agentContractText({engine_id:'mujoco'}),/末端位姿.*IK/);
  assert.match(agentContractText({engine_id:'mujoco'},'autonomous'),/VLA 工具/);
});

test('autonomous CLI modes save independently, retain tool credentials, and return to action mode',async()=>{
  const tool={name:'vision',kind:'perception',model:'vision-model',description:'Locate relevant objects',endpoint:'http://127.0.0.1:9010/tool',timeout_s:60,has_api_key:true};
  for(const [harness,provider] of [['codex_cli','openai'],['claude_code','anthropic'],['dsh','compatible']]){
    const ui=setup({...defaults,harness,provider,harness_mode:'autonomous',autonomy_timeout_s:1200,autonomy_policy_kind:'vla',autonomy_tools:[tool]});await ui.open();
    assert.equal(ui.element('config-harness-mode').value,'autonomous');assert.equal(ui.element('autonomy-settings').hidden,false);
    assert.equal(ui.element('config-autonomy-policy').value,'vla');assert.equal(ui.element('apply-agent-config').disabled,false);
    assert.match(ui.element('config-rounds-label').textContent,/工具交互/);
    const field=key=>ui.element('config-autonomy-tools').querySelectorAll('input,select,textarea').find(node=>node.name===`autonomy-tool-${key}`);
    assert.match(field('api_key').placeholder,/留空保留/);field('api_key').value='new-tool-fixture-key';
    ui.element('config-autonomy-timeout').value='1800';
    ui.element('config-harness-mode').value='action';await ui.trigger('config-harness-mode');
    assert.equal(ui.element('autonomy-settings').hidden,true);assert.equal(field('api_key').disabled,true);
    ui.element('config-harness-mode').value='autonomous';await ui.trigger('config-harness-mode');
    assert.equal(field('api_key').value,'new-tool-fixture-key');assert.equal(field('api_key').disabled,false);
    await ui.submit();const sent=ui.calls.find(call=>call.path==='config'&&call.body).body;
    assert.equal(sent.harness_mode,'autonomous');assert.equal(sent.autonomy_timeout_s,1800);assert.equal(sent.autonomy_policy_kind,'vla');assert.equal(sent.autonomy_tools[0].api_key,'new-tool-fixture-key');
    assert.equal(Object.hasOwn(sent.autonomy_tools[0],'has_api_key'),false);
    assert.match(ui.element('agent-harness-name').textContent,/自主工具编排/);assert.equal(ui.element('agent-one-round').disabled,true);
    await ui.open();assert.equal(field('api_key').value,'');assert.match(field('api_key').placeholder,/留空保留/);
    ui.element('config-harness-mode').value='action';await ui.trigger('config-harness-mode');await ui.submit();
    const action=ui.calls.filter(call=>call.path==='config'&&call.body).at(-1).body;
    assert.equal(action.harness_mode,'action');assert.equal(action.autonomy_tools.length,1);assert.equal(action.autonomy_tools[0].api_key,'');
    await ui.open();ui.element('config-harness-mode').value='autonomous';await ui.trigger('config-harness-mode');assert.match(field('api_key').placeholder,/留空保留/);
  }
});

test('only supported harnesses can save autonomous mode and selecting action restores compatibility',async()=>{
  for(const harness of ['workbench','http']){
    const ui=setup({...defaults,harness});await ui.open();ui.element('config-harness-mode').value='autonomous';await ui.trigger('config-harness-mode');
    assert.equal(ui.element('apply-agent-config').disabled,true);assert.match(ui.element('harness-compatibility').textContent,/自主工具编排支持/);
    await ui.submit();assert.equal(ui.calls.filter(call=>call.body&&call.path==='config').length,0);
    ui.element('config-harness-mode').value='action';await ui.trigger('config-harness-mode');assert.equal(ui.element('apply-agent-config').disabled,false);
  }
});

test('tool editor adds, edits and removes explicit tools without exposing saved keys',async()=>{
  const ui=setup({...defaults,harness:'dsh',harness_mode:'autonomous'});await ui.open();await ui.trigger('add-autonomy-tool','click');
  const field=key=>ui.element('config-autonomy-tools').querySelectorAll('input,select,textarea').find(node=>node.name===`autonomy-tool-${key}`);
  for(const [key,value] of Object.entries({name:'decide',kind:'decision',model:'router',description:'Select next subgoal',endpoint:'https://tools.example/decision',api_key:'tool-key',timeout_s:'120'}))field(key).value=value;
  await ui.submit();assert.equal(ui.calls.find(call=>call.path==='config'&&call.body).body.autonomy_tools[0].kind,'decision');
  await ui.open();assert.match(field('api_key').placeholder,/留空保留/);
  field('endpoint').value='https://new.example/decision';field('endpoint').listeners.input();assert.doesNotMatch(field('api_key').placeholder,/已有密钥/);
  const remove=ui.element('config-autonomy-tools').querySelectorAll('button')[0];remove.listeners.click();await ui.submit();
  assert.equal(ui.calls.filter(call=>call.path==='config'&&call.body).at(-1).body.autonomy_tools.length,0);
});

test('autonomous public activity shows plans, real timing and aggregate boundaries without fabricated request duration',()=>{
  const html=autonomyActivityMarkup({plan:{steps:['Inspect <scene>','Lift cube'],current_step:1,reason:'Keep the grip stable'},harness_events:[
    {type:'router_gateway',protocol:'responses',targets:['qwen','astra'],implementation:'fixture gateway'},
    {type:'model_output',content:'Plan <script>',usage:{total_tokens:42},usage_scope:'harness_session'},
    {type:'model_output',content:'Verified by feedback',inference_s:1.25},
    {type:'tool_call',name:'execute_action',arguments:{action:'lift'}},
    {type:'tool_result',result:{success:false}}],harness_timing:{harness_session_s:12,tool_wall_s:3}});
  assert.match(html,/当前步骤/);assert.match(html,/Inspect &lt;scene&gt;/);assert.match(html,/概率 Router 网关/);
  assert.match(html,/qwen/);assert.match(html,/fixture gateway/);assert.match(html,/模型请求耗时：未返回/);
  assert.match(html,/模型请求耗时：1\.25 s/);assert.match(html,/完整会话汇总/);assert.match(html,/会话 12\.00 s/);assert.match(html,/工具反馈/);assert.doesNotMatch(html,/<script>|NaN|undefined/);
  const round=roundMarkup({round:1,status:'complete',calls:[{status:'complete',current_wait_s:12,inference_s:null}]},'test');
  assert.match(round,/调用 \/ 未返回/);assert.doesNotMatch(round,/12\.00 s/);
});

test('Claude Code and dsh save and reopen independent model connection and token settings',async()=>{
  for(const [harness,provider] of [['claude_code','anthropic'],['dsh','openai'],['dsh','compatible'],['dsh','anthropic']]){
    const ui=setup({...defaults,harness,provider,model:'route/robot-model',max_output_tokens:32768});await ui.open();
    assert.equal(ui.element('apply-agent-config').disabled,false,`${harness}/${provider}`);
    assert.equal(ui.element('api-config-fields').hidden,false);
    assert.equal(ui.element('config-output-tokens').disabled,false);
    ui.element('config-api-key').value='new-model-key';
    await ui.submit();
    const sent=ui.calls.find(call=>call.path==='config'&&call.body).body;
    assert.equal(sent.harness,harness);assert.equal(sent.provider,provider);
    assert.equal(sent.model,'route/robot-model');assert.equal(sent.base_url,defaults.base_url);
    assert.equal(sent.api_key,'new-model-key');assert.equal(sent.max_output_tokens,32768);
    assert.equal(sent.forward_model_key,false);assert.equal(sent.harness_api_key,'');
    assert.equal(ui.element('agent-config-dialog').open,false);
    assert.match(ui.element('agent-harness-name').textContent,harness==='dsh'?/DeepSeek Harness/:/Claude Code/);
    await ui.open();
    assert.equal(ui.element('config-harness').value,harness);assert.equal(ui.element('config-provider').value,provider);
    assert.equal(ui.element('config-model').value,'route/robot-model');assert.equal(ui.element('config-base-url').value,defaults.base_url);
    assert.equal(ui.element('config-api-key').value,'');assert.match(ui.element('config-api-key').placeholder,/已有密钥/);
  }
});

test('unfinished HTTP harness drafts do not block saving a different CLI harness',async()=>{
  for(const [harness,provider] of [['claude_code','anthropic'],['dsh','openai']]){
    const ui=setup({...defaults,harness:'http',provider});await ui.open();
    ui.element('config-harness-url').value='unfinished-http-url';
    ui.element('config-harness-api-key').value='unused-harness-draft-key';
    ui.element('config-forward-model-key').checked=true;
    ui.element('config-api-key').value='chosen-model-key';
    ui.element('config-harness').value=harness;await ui.trigger('config-harness');
    assert.equal(ui.element('harness-http-fields').hidden,true);
    assert.equal(ui.element('apply-agent-config').disabled,false);
    // Switching back before saving must keep the user's unfinished draft.
    ui.element('config-harness').value='http';await ui.trigger('config-harness');
    assert.equal(ui.element('config-harness-url').value,'unfinished-http-url');
    assert.equal(ui.element('config-harness-api-key').value,'unused-harness-draft-key');
    ui.element('config-harness').value=harness;await ui.trigger('config-harness');
    await ui.submit();
    const sent=ui.calls.find(call=>call.path==='config'&&call.body).body;
    assert.equal(sent.harness,harness);assert.equal(sent.provider,provider);
    assert.equal(sent.harness_url,'');assert.equal(sent.harness_api_key,'');
    assert.equal(sent.forward_model_key,false);
    assert.equal(sent.base_url,defaults.base_url);assert.equal(sent.model,defaults.model);
    assert.equal(sent.api_key,'chosen-model-key');
    assert.equal(ui.element('agent-config-dialog').open,false);
    assert.equal(ui.element('config-harness-url').value,'unfinished-http-url');
  }
});

test('new CLI harnesses block mismatched protocols without changing entered model fields',async()=>{
  for(const [harness,provider] of [['claude_code','openai'],['claude_code','compatible'],['claude_code','codex'],['dsh','codex'],['dsh','custom']]){
    const ui=setup({...defaults,harness:'workbench',provider});await ui.open();
    ui.element('config-harness').value=harness;await ui.trigger('config-harness');
    assert.equal(ui.element('apply-agent-config').disabled,true,`${harness}/${provider}`);
    assert.equal(ui.element('harness-compatibility').hidden,false);
    await ui.submit();
    assert.equal(ui.calls.filter(call=>call.path==='config'&&call.body).length,0);
    assert.equal(ui.element('config-provider').value,provider);
    assert.equal(ui.element('config-model').value,defaults.model);
    assert.equal(ui.element('config-base-url').value,defaults.base_url);
    assert.equal(ui.element('agent-config-dialog').open,true);
  }
});

test('CLI unsupported effort blocks saving and service default restores a valid form',async()=>{
  for(const [harness,provider,effort] of [['claude_code','anthropic','minimal'],['dsh','openai','ultra']]){
    const ui=setup({...defaults,harness,provider,reasoning:effort},{levels:['high',effort],source:'service_metadata'});await ui.open();
    assert.equal(ui.element('config-reasoning').value,effort);
    assert.equal(ui.element('apply-agent-config').disabled,true);
    assert.match(ui.element('harness-compatibility').textContent,/推理强度/);
    await ui.submit();assert.equal(ui.calls.filter(call=>call.path==='config'&&call.body).length,0);
    ui.element('config-reasoning').value='';await ui.trigger('config-reasoning');
    assert.equal(ui.element('apply-agent-config').disabled,false);
    await ui.submit();assert.equal(ui.calls.find(call=>call.path==='config'&&call.body).body.reasoning,null);
  }
});

test('disabled DeepSeek thinking ignores stale effort while preserving it for an explicit re-enable',async()=>{
  const ui=setup({...defaults,harness:'dsh',provider:'compatible',base_url:'https://api.deepseek.com',
    deepseek_thinking:'disabled',reasoning:'ultra'},{levels:['high','ultra'],source:'service_metadata'});await ui.open();
  assert.equal(ui.element('config-reasoning').disabled,true);
  assert.equal(ui.element('apply-agent-config').disabled,false);
  ui.element('config-deepseek-thinking').value='enabled';await ui.trigger('config-deepseek-thinking');
  assert.equal(ui.element('config-reasoning').disabled,false);
  assert.equal(ui.element('apply-agent-config').disabled,true);
  await ui.submit();assert.equal(ui.calls.filter(call=>call.path==='config'&&call.body).length,0);
  ui.element('config-deepseek-thinking').value='disabled';await ui.trigger('config-deepseek-thinking');
  await ui.submit();
  const saved=ui.calls.find(call=>call.path==='config'&&call.body).body;
  assert.equal(saved.deepseek_thinking,'disabled');
  assert.equal(ui.element('agent-config-dialog').open,false);
});

test('unsupported harness/model pair shows the reason and never saves or silently changes protocol',async()=>{
  const ui=setup({...defaults,provider:'anthropic',harness:'workbench'});await ui.open();
  ui.element('config-harness').value='codex_cli';await ui.trigger('config-harness');
  assert.equal(ui.element('apply-agent-config').disabled,true);
  assert.equal(ui.element('harness-compatibility').hidden,false);
  assert.match(ui.element('harness-compatibility').textContent,/不直接支持/);
  await ui.submit();
  assert.equal(ui.calls.filter(call=>call.path==='config'&&call.body).length,0);
  assert.equal(ui.element('config-provider').value,'anthropic');
  assert.equal(ui.element('agent-config-dialog').open,true);
});

test('HTTP harness endpoint and credential are independent from the selected model and clear after saving',async()=>{
  const ui=setup({...defaults,harness:'http'});await ui.open();
  ui.element('config-harness-url').value='https://harness.example/agent';
  ui.element('config-harness-api-key').value='harness-fixture-key';
  ui.element('config-api-key').value='model-fixture-key';
  await ui.submit();
  const sent=ui.calls.find(call=>call.path==='config'&&call.body).body;
  assert.equal(sent.harness,'http');assert.equal(sent.provider,'openai');
  assert.equal(sent.harness_url,'https://harness.example/agent');
  assert.equal(sent.harness_api_key,'harness-fixture-key');
  assert.equal(sent.base_url,'https://router.example/v1');assert.equal(sent.api_key,'model-fixture-key');
  assert.equal(sent.forward_model_key,false);
  assert.equal(ui.element('config-api-key').value,'');assert.equal(ui.element('config-harness-api-key').value,'');
  assert.equal(ui.element('agent-config-dialog').open,false);
  assert.match(ui.element('agent-harness-name').textContent,/自定义 HTTP/);
  assert.match(ui.element('agent-provider-name').textContent,/Responses API/);
});

test('model key forwarding is opt-in for one harness destination and URL edits revoke it',async()=>{
  const ui=setup({...defaults,harness:'http',forward_model_key:true});await ui.open();
  assert.equal(ui.element('config-forward-model-key').checked,true);
  ui.element('config-harness-url').value='https://another-harness.example/agent';await ui.trigger('config-harness-url','input');
  assert.equal(ui.element('config-forward-model-key').checked,false);
  assert.match(ui.element('harness-forward-help').textContent,/默认只发送模型协议/);
  ui.element('config-forward-model-key').checked=true;await ui.trigger('config-forward-model-key');
  assert.match(ui.element('harness-forward-help').textContent,/another-harness.example/);
  await ui.submit();assert.equal(ui.calls.find(call=>call.path==='config'&&call.body).body.forward_model_key,true);
});

test('legacy Codex and custom Agent settings render their actual execution paths',async()=>{
  for(const provider of ['codex','custom']){
    const legacy={...defaults,provider,base_url:provider==='custom'?'https://legacy.example/agent':defaults.base_url};
    delete legacy.harness;delete legacy.harness_url;delete legacy.has_harness_api_key;
    const ui=setup(legacy);await ui.open();
    assert.equal(ui.element('config-harness').value,'');
    assert.equal(ui.element('api-config-fields').hidden,true);
    if(provider==='custom'){
      assert.equal(ui.element('config-harness-url').value,'https://legacy.example/agent');
      assert.match(ui.element('config-harness-api-key').placeholder,/当前 harness 已有密钥/);
    }
  }
});

test('capability lookup uses model credentials only, never the external harness credential',async()=>{
  const ui=setup({...defaults,harness:'http'});await ui.open();
  ui.element('config-api-key').value='model-fixture-key';ui.element('config-harness-api-key').value='harness-fixture-key';
  await ui.trigger('refresh-model-capabilities','click');
  const lookup=ui.calls.filter(call=>call.path==='model-capabilities').at(-1).body;
  assert.deepEqual(lookup,{provider:'openai',model:'routing-model',base_url:'https://router.example/v1',api_key:'model-fixture-key'});
  assert.doesNotMatch(JSON.stringify(lookup),/harness-fixture-key|harness_url|harness_api_key/);
});

test('Router summary identifies active API targets and does not advertise the unused Codex connection',async()=>{
  const router={enabled:true,seed:42,targets:[
    {id:'qwen',model:'Qwen3.8-Flash-Next',weight:3,provider:'compatible',base_url:'https://qwen.example/v1'},
    {id:'astra',model:'gpt-6-astra',weight:7,provider:'openai',base_url:'https://astra.example/v1'},
    {id:'unused',model:'unused-model',weight:0,provider:'compatible',base_url:''}
  ]};
  const config={...defaults,provider:'codex',harness:'workbench',model:'gpt-6-astra',router};
  const ui=setup(config);await ui.open();
  assert.equal(ui.element('config-provider').disabled,true);
  assert.equal(ui.element('refresh-model-capabilities').disabled,true);
  assert.equal(ui.element('model-capability-help').hidden,true);
  assert.equal(ui.element('apply-agent-config').disabled,false);
  await ui.submit();
  assert.match(ui.element('agent-provider-name').textContent,/2 路独立 API \/ 30\.0% \/ 70\.0%/);
  assert.doesNotMatch(ui.element('agent-provider-name').textContent,/Codex/);
  assert.doesNotMatch(ui.element('agent-model-name').textContent,/unused-model/);
  const single=setup({...config,harness:'codex_cli',router:{...router,enabled:false}});await single.open();await single.submit();
  assert.equal(single.element('refresh-model-capabilities').disabled,false);
  assert.equal(single.element('model-capability-help').hidden,false);
  assert.match(single.element('agent-provider-name').textContent,/Codex/);
});

test('uni-robot-agent saves mixed GPT Responses and Chat Completions Router targets',async()=>{
  const targets=[
    {id:'qwen',model:'qwen-planner',weight:80,provider:'compatible',base_url:'https://qwen.example/v1'},
    {id:'astra',model:'astra-planner',weight:20,provider:'openai',base_url:'https://astra.example/v1'}
  ];
  const router={enabled:true,seed:42,targets};
  const ui=setup({...defaults,harness:'uni_robot_agent',harness_mode:'autonomous',router});await ui.open();
  assert.equal(ui.element('apply-agent-config').disabled,false);
  await ui.submit();
  const saved=ui.calls.filter(call=>call.path==='config'&&call.body).at(-1).body;
  assert.equal(saved.harness,'uni_robot_agent');assert.equal(saved.harness_mode,'autonomous');
  assert.deepEqual(saved.router.targets.map(target=>target.provider),['compatible','openai']);

  const mixed=setup({...defaults,harness:'uni_robot_agent',harness_mode:'autonomous',
    router:{...router,targets:[targets[0],{...targets[1],provider:'anthropic'}]}});await mixed.open();
  assert.equal(mixed.element('apply-agent-config').disabled,true);
  assert.match(mixed.element('harness-compatibility').textContent,/Claude Messages/);
});
