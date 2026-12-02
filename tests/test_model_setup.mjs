import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {dom} from './dom_fixture.mjs';
import {createModelServicePicker,identifyModelService} from '../src/model_services.js';
import {installModelSetup} from '../src/model_setup.js';
import {createRouterEditor} from '../src/model_router.js';
import vm from 'node:vm';

function fixture({provider='compatible',url='https://api.deepseek.com',model='deepseek-flash'}={}){
  const {document,Event}=dom('<main><label>协议<select id="p"><option value=""></option><option value="compatible">兼容</option><option value="openai">Responses</option><option value="anthropic">Messages</option><option value="codex">登录</option><option value="custom">托管</option></select></label><label>地址<input id="u"></label><label>密钥<input id="k" type="password"></label><label>模型<input id="m"></label></main>');
  const fields={provider:document.getElementById('p'),url:document.getElementById('u'),key:document.getElementById('k'),model:document.getElementById('m')};
  fields.provider.value=provider;fields.url.value=url;fields.model.value=model;
  const picker=createModelServicePicker({...fields,mount:document.querySelector('main'),allowManaged:true});
  const service=picker.root.querySelector('[data-service=name]'),region=picker.root.querySelector('[data-service=region]');
  const choose=(id,el=service)=>{el.value=id;el.dispatchEvent(new Event('change',{bubbles:true}));};
  return {...fields,picker,document,Event,service,region,choose};
}

test('official matching uses exact protocol and endpoint, never a model name or substring',()=>{
  assert.deepEqual(identifyModelService('compatible','https://api.deepseek.com/v1/'),{id:'deepseek',region:undefined});
  assert.equal(identifyModelService('openai','https://api.deepseek.com').id,'custom');
  for(const url of ['https://api.deepseek.com.evil.test','https://user@api.deepseek.com','https://api.deepseek.com/beta','https://trial.cn-beijing.maas.aliyuncs.com/compatible-mode/v1','https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1'])assert.equal(identifyModelService('compatible',url).id,'custom');
  assert.deepEqual(identifyModelService('compatible','https://dashscope-intl.aliyuncs.com/compatible-mode/v1'),{id:'qwen',region:'singapore'});
  assert.equal(identifyModelService('codex','https://api.openai.com/v1').id,'codex');
});

test('opening an official connection does not rewrite aliases, saved credentials or model choice',()=>{
  const f=fixture({url:'https://api.deepseek.com/v1/'});f.key.value='typed-test-only';
  f.picker.sync({reset:true});f.choose('deepseek');
  assert.equal(f.url.value,'https://api.deepseek.com/v1/');assert.equal(f.key.value,'typed-test-only');
  assert.equal(f.model.value,'deepseek-flash');assert.equal(f.url.closest('label').hidden,true);
  assert.equal(f.provider.closest('label').hidden,true);assert.equal(f.service.value,'deepseek');f.picker.destroy();
});

test('switching service applies the correct protocol/address before any listener sees it and clears the key',()=>{
  const f=fixture(),events=[];f.key.value='do-not-forward';
  f.provider.addEventListener('change',()=>events.push([f.provider.value,f.url.value,f.key.value,f.model.value]));
  f.choose('anthropic');
  assert.deepEqual(events,[['anthropic','https://api.anthropic.com','','']]);
  assert.equal(f.service.value,'anthropic');assert.equal(f.url.value,'https://api.anthropic.com');
  f.key.value='second-key';f.model.value='claude-test';f.choose('kimi');
  assert.equal(f.provider.value,'compatible');assert.equal(f.url.value,'https://api.moonshot.cn/v1');assert.equal(f.key.value,'');assert.equal(f.model.value,'');f.picker.destroy();
});

test('regions are explicit and clear credentials while keeping the current model',()=>{
  const f=fixture();f.choose('qwen');f.model.value='qwen-test';f.key.value='beijing-only';
  f.choose('singapore',f.region);
  assert.equal(f.url.value,'https://dashscope-intl.aliyuncs.com/compatible-mode/v1');assert.equal(f.key.value,'');assert.equal(f.model.value,'qwen-test');assert.equal(f.region.value,'singapore');
  f.choose('hongkong',f.region);assert.equal(f.url.value,'https://cn-hongkong.dashscope.aliyuncs.com/compatible-mode/v1');f.picker.destroy();
});

test('custom proxy settings survive opening, custom escape hatch and model edits unchanged',()=>{
  const f=fixture({url:'https://gateway.example/v1',model:'deepseek-flash'});f.key.value='proxy-key';
  assert.equal(f.service.value,'custom');assert.equal(f.url.closest('label').hidden,false);
  f.picker.sync({reset:true});assert.equal(f.url.value,'https://gateway.example/v1');assert.equal(f.key.value,'proxy-key');
  f.picker.destroy();
  const official=fixture();official.key.value='existing-key';official.picker.root.querySelector('[data-service=custom]').click();
  assert.equal(official.service.value,'custom');assert.equal(official.url.closest('label').hidden,false);
  assert.equal(official.url.readOnly,false);assert.equal(official.key.value,'existing-key');
  official.model.value='another-model';assert.equal(official.url.value,'https://api.deepseek.com');official.picker.destroy();
});

test('a disabled primary connection cannot be changed while Router owns model selection',async()=>{
  const f=fixture();f.provider.disabled=true;await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(f.service.disabled,true);f.choose('anthropic');assert.equal(f.provider.value,'compatible');assert.equal(f.url.value,'https://api.deepseek.com');
  f.provider.disabled=false;await new Promise(resolve=>setTimeout(resolve,0));assert.equal(f.service.disabled,false);f.picker.destroy();
});

test('reopening the dialog syncs a newly loaded saved connection without carrying previous form state',()=>{
  const f=fixture();f.choose('custom');f.provider.value='anthropic';f.url.value='https://api.anthropic.com';f.model.value='saved-claude';f.key.value='';
  f.picker.sync({reset:true});assert.equal(f.service.value,'anthropic');assert.equal(f.model.value,'saved-claude');assert.equal(f.key.value,'');f.picker.destroy();
});

test('method editor updates its original JSON handlers without resetting an unchanged execution protocol',()=>{
  const f=fixture({url:'https://api.deepseek.com'});f.picker.destroy();f.picker.root.remove();
  let payload={provider:'compatible',harness:'uni_robot_agent',model:'deepseek-flash',base_url:f.url.value},providerChanges=0;
  f.provider.addEventListener('change',()=>{providerChanges++;payload={provider:f.provider.value,model:f.model.value,base_url:''};f.url.value='';});
  f.url.addEventListener('change',()=>{payload={...payload,provider:f.provider.value,model:f.model.value,base_url:f.url.value};f.url.closest('label').hidden=false;});
  const picker=createModelServicePicker({provider:f.provider,url:f.url,model:f.model,mount:f.document.querySelector('main'),urlEvent:'change'});
  const select=picker.root.querySelector('[data-service=name]');select.value='qwen';select.dispatchEvent(new f.Event('change',{bubbles:true}));
  assert.equal(providerChanges,0);assert.equal(payload.harness,'uni_robot_agent');assert.equal(payload.base_url,'https://dashscope.aliyuncs.com/compatible-mode/v1');
  assert.equal(f.url.closest('label').hidden,true);assert.equal(select.required,false);picker.destroy();
});

test('enhancement keeps native controls and handlers, folds optional settings, and survives Router reload',async()=>{
  const html=readFileSync(new URL('../index.html',import.meta.url),'utf8'),{document,Event}=dom(html);
  const get=id=>document.getElementById(id),form=get('agent-config-form');
  const ids=[...form.querySelectorAll('[id]')].map(node=>[node.id,node]);
  get('config-harness').value='uni_robot_agent';get('config-harness-mode').value='autonomous';
  get('config-provider').value='compatible';get('config-base-url').value='https://api.deepseek.com/v1';get('config-model').value='deepseek-flash';
  let changes=0;get('config-provider').addEventListener('change',()=>changes++);
  const router=createRouterEditor(get('probability-router-editor'));
  const config={enabled:true,targets:[{id:'a',provider:'compatible',model:'kimi-test',base_url:'https://api.moonshot.cn/v1',weight:1,has_api_key:true}]};
  router.load(config);const setup=installModelSetup(document);
  for(const [id,node] of ids){assert.equal(get(id),node,id);assert.equal(form.contains(node),true,id);}
  assert.equal(form.firstElementChild.className,'model-setup-basics');
  assert.equal(get('config-reasoning').closest('details').hasAttribute('open'),false);
  assert.equal(get('config-harness').value,'uni_robot_agent');assert.equal(get('config-harness-mode').value,'autonomous');
  assert.equal(get('config-base-url').value,'https://api.deepseek.com/v1');assert.equal(changes,0);
  let card=document.querySelector('.router-target');assert.equal(card.querySelector('[data-service=name]').value,'kimi');
  card.querySelector('[data-field=api_key]').value='router-test-key';
  const service=card.querySelector('[data-service=name]');service.value='zhipu';service.dispatchEvent(new Event('change',{bubbles:true}));
  const payload=router.read();assert.equal(payload.targets[0].base_url,'https://open.bigmodel.cn/api/paas/v4');assert.equal(payload.targets[0].api_key,'');
  router.load(config);await new Promise(resolve=>setTimeout(resolve,0));card=document.querySelector('.router-target');
  assert.equal(card.querySelectorAll('.model-service-picker').length,1);assert.equal(card.querySelector('[data-service=name]').value,'kimi');
  assert.equal(get('config-provider').value,'compatible');assert.equal(get('config-model').value,'deepseek-flash');
  get('config-provider').value='openai';get('config-base-url').value='https://api.openai.com/v1';get('agent-config-dialog').setAttribute('open','');
  await new Promise(resolve=>setTimeout(resolve,0));assert.equal(setup.picker.root.querySelector('[data-service=name]').value,'openai');
  setup.disconnect();
});

test('real workbench restructuring keeps every enhanced control inside the padded scrolling region',async()=>{
  const html=readFileSync(new URL('../index.html',import.meta.url),'utf8');
  const {document}=dom(html.match(/<body[^>]*>([\s\S]*?)<\/body>/i)[1]);
  const reference=document.createElement('div');reference.id='manual-reference';document.body.append(reference);
  const observations=[];
  const Observer=class{constructor(callback){this.callback=callback;}observe(target,options){observations.push({target,options,callback:this.callback});}};
  const source=readFileSync(new URL('../src/workbench_view.js',import.meta.url),'utf8');
  const fn=source.slice(source.indexOf('function refineConfigDialog('),source.indexOf('export function refineWorkbench'));
  vm.runInNewContext(fn+'\nrefineConfigDialog(document.getElementById("agent-config-dialog"));',{document,$:selector=>document.querySelector(selector),MutationObserver:Observer});
  const get=id=>document.getElementById(id),form=get('agent-config-form'),fields=form.querySelector('.tieract-config-fields');
  const controls=[...form.querySelectorAll('input,select,button')];
  get('config-provider').value='codex';get('config-harness').value='uni_robot_agent';
  const single=form.querySelector('.tieract-single-model'),actions=form.querySelector('.tieract-config-actions');
  const setup=installModelSetup(document);
  assert.deepEqual([...form.children],[fields,actions]);
  assert.equal(form.querySelector('.model-service-picker').closest('.tieract-config-fields'),fields);
  assert.equal(form.querySelector('.model-setup-basics'),single);
  assert.equal(get('config-harness').closest('.model-setup-execution')?.parentElement,fields);
  assert.equal(get('config-rounds').closest('.model-execution-fields')!=null,true);
  assert.equal(get('config-timeout').closest('.model-setup-advanced')!=null,true);
  assert.equal(get('config-reasoning').closest('.model-setup-basics'),single);
  assert.equal(get('connection-validation').closest('.model-setup-basics'),single);
  assert.equal(get('config-error').parentElement,actions);assert.equal(get('apply-agent-config').parentElement,actions);
  for(const control of controls)assert.equal(form.contains(control),true,control.id);
  for(const id of ['harness-help','harness-mode-help','config-rounds-help'])assert.equal(get(id).parentElement,reference);
  get('config-provider').disabled=true;
  for(const item of observations.filter(item=>item.target===get('config-provider')))item.callback();
  await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(single.hidden,true);assert.equal(setup.picker.root.querySelector('select').disabled,true);
  get('config-provider').disabled=false;
  for(const item of observations.filter(item=>item.target===get('config-provider')))item.callback();
  await new Promise(resolve=>setTimeout(resolve,0));assert.equal(single.hidden,false);
  assert.equal(installModelSetup(document),undefined);assert.equal(form.querySelectorAll('.model-service-picker').length,1);
  setup.disconnect();
});
