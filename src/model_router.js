import {workspaceSession} from './workspace_session.js';
import {renderConnectionResult,createDiagnosticEpoch} from './model_diagnostics.js';
import {installRouterCapabilities} from './router_capabilities.js';
import {installRouterCatalogPicker} from './router_catalog_picker.js';
import {catalogModelLink,managedCatalogRef} from './catalog_model_picker.js';
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const routerStrategies = [
  ['weighted', '加权随机'],
  ['decision_model', '决策模型'],
  ['priority', '固定优先'],
];
export const routerStrategyLabel = value => routerStrategies.find(([key])=>key===value)?.[1] || '加权随机';
export function routerPreset(){return {enabled:false,seed:null,targets:[
  {id:'qwen',weight:80,provider:'compatible',model:'Qwen3.8-Flash-Next',base_url:'',reasoning:null,max_output_tokens:16384,timeout_s:120},
  {id:'astra',weight:20,provider:'openai',model:'gpt-6-astra',base_url:'https://api.openai.com/v1',reasoning:null,max_output_tokens:16384,timeout_s:120}
]};}
export function routerProbabilities(targets){const total=targets.reduce((s,t)=>s+Number(t.weight),0);return targets.map(t=>total>0?Number(t.weight)/total:0);}
export function isDeepSeekTarget(target){const model=String(target?.model||'').toLowerCase();let host='';try{host=new URL(target?.base_url||'').hostname.toLowerCase();}catch{}return model.startsWith('deepseek')||host==='api.deepseek.com'||host.endsWith('.api.deepseek.com');}
export function routerConfigError(config,harness,mode){
  if(!config.enabled)return '';
  const supported=harness==='workbench'&&mode==='action'||['uni_robot_agent','qwen_code'].includes(harness)&&mode==='autonomous';
  if(!supported)return '路由支持工作台的受限动作决策，以及 uni-robot-agent、Qwen Code 的自主工具编排。';
  if(!config.targets.some(t=>t.weight>0))return '至少一个模型的权重必须大于 0。';
  if(config.targets.some(t=>!Number.isFinite(t.weight)||t.weight<0))return '模型权重须为非负有限数值。';
  if(config.targets.some(t=>t.weight>0&&!t.base_url))return '请填写每个正权重模型的服务地址。';
  if(config.strategy==='decision_model'&&!config.targets.some(t=>
    t.id===config.decision_target_id&&t.weight>0&&t.provider==='compatible'&&managedCatalogRef(t.catalog_ref)))
    return '决策模型必须是已启用的 Chat Completions 目录目标，可在模型路由表中调整。';
  if(harness==='uni_robot_agent'){
    const active=config.targets.filter(t=>t.weight>0);
    if(active.some(t=>t.provider==='anthropic')&&active.some(t=>t.provider!=='anthropic'))return 'Claude Messages 目标不能与 Responses 或 Chat Completions 目标混用。';
  }
  return '';
}

export function createRouterEditor(root,onChange=()=>{},onValidate=null,onCapabilities=null){
  const document=root.ownerDocument;
  let loaded={enabled:false,seed:null,targets:[]};
  const references=new WeakMap();
  root.innerHTML=`<div class="router-heading"><h3 class="agent-config-section">请求级模型路由</h3><label class="router-enable"><input type="checkbox" data-router="enabled">启用 Router</label></div><div data-router="settings"><p class="config-help"><span data-router="strategy"></span> · <a href="#/routing/model-table">维护模型路由表</a></p><div class="router-targets"></div><p class="router-probabilities config-help" role="status"></p><div class="router-buttons"><button type="button" data-router="add" class="secondary">添加旧版直连</button><button type="button" data-router="validate" class="secondary">验证旧版连接</button></div><div data-router="validation" class="connection-validation" role="status" aria-live="polite" hidden></div><details class="router-options"><summary>抽样与计费</summary><label>Router 随机种子<input data-router="seed" type="number" min="0" max="9007199254740991" step="1" placeholder="留空自动生成并记录，与场景种子独立"></label><p class="config-help">权重自动归一化为每次请求概率。工作台按动作请求抽样；uni-robot-agent 拦截规划器的每次 HTTP 请求，GPT Responses 与 Qwen、Kimi、DeepSeek 的 Chat Completions 可混合路由。</p><p class="config-help">费用无法确认时显示未知。<span data-router="key-storage"></span></p></details></div>`;
  const list=root.querySelector('.router-targets'),enabled=root.querySelector('[data-router=enabled]'),seed=root.querySelector('[data-router=seed]');
  const validation=root.querySelector('[data-router=validation]'),validateButton=root.querySelector('[data-router=validate]');
  const validationEpoch=createDiagnosticEpoch();let validating=false;
  const resetCapabilities=onCapabilities?installRouterCapabilities(root,root.querySelector('.router-buttons'),list,()=>onCapabilities(legacyConfig())):()=>{};
  function invalidateValidation(){validationEpoch.invalidate();validation.hidden=true;validation.replaceChildren();}
  function card(t){const el=document.createElement('fieldset');el.className='router-target';el.dataset.id=t.id;el.setAttribute('aria-label',`路由目标 ${t.id}`);el.innerHTML=`<div class="router-target-heading"><label>模型名称<input data-field="model" value="${esc(t.model)}" autocomplete="off" required maxlength="120"></label><label>权重<input data-field="weight" type="number" min="0" step="any" value="${t.weight}" required></label><button type="button" class="router-remove" data-remove aria-label="移除 ${esc(t.id)}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13M10 10v7M14 10v7"/></svg></button></div><div class="router-target-meta"><span class="router-target-probability"></span><span class="router-target-connection"></span></div><details class="router-connection"><summary>连接参数</summary><div class="config-columns"><label>模型协议<select data-field="provider"><option value="compatible">Chat Completions · Qwen / Kimi / DeepSeek</option><option value="openai">Responses API · GPT</option><option value="anthropic">Claude Messages</option></select></label><label>API 地址<input data-field="base_url" type="url" value="${esc(t.base_url)}" placeholder="填写实际模型服务地址" autocomplete="off"></label></div><label>API Key<input data-field="api_key" type="password" autocomplete="new-password" placeholder="${t.has_api_key?'当前目标已有密钥，留空保留':'输入 API Key'}"></label></details><details class="router-advanced"><summary>高级参数</summary><div class="config-columns"><label>原生推理等级<input data-field="reasoning" value="${esc(t.reasoning)}" placeholder="留空：服务默认" pattern="[A-Za-z0-9_.-]+"></label><label data-field-wrap="deepseek_thinking" hidden>DeepSeek 思考<select data-field="deepseek_thinking"><option value="enabled">启用</option><option value="disabled">禁用</option></select></label><label>输出上限 / tokens<input data-field="max_output_tokens" type="number" min="512" step="1" value="${t.max_output_tokens??16384}" required></label><label>超时 / 秒<input data-field="timeout_s" type="number" min="15" max="600" value="${t.timeout_s??120}" required></label></div><div class="router-pricing"><h4>服务单价 / USD / 百万 tokens</h4><div class="config-columns"><label>输入<input data-field="price_input" type="number" min="0" step="any" value="${t.price?.input??''}"></label><label>输出<input data-field="price_output" type="number" min="0" step="any" value="${t.price?.output??''}"></label><label>缓存命中<input data-field="price_cached_input" type="number" min="0" step="any" value="${t.price?.cached_input??''}"></label></div><label>报价来源或说明<input data-field="price_source" value="${esc(t.price?.source)}" maxlength="500" placeholder="服务价目表链接或报价说明"></label></div></details>`;
    if(t.note)el.dataset.note=t.note;
    const reference=managedCatalogRef(t.catalog_ref);
    if(reference){
      references.set(el,reference);
      el.setAttribute('data-catalog-managed','');
      el.querySelector('[data-field=model]').readOnly=true;
      el.querySelector('.router-connection').hidden=true;
      const link=document.createElement('a');
      link.href=catalogModelLink(reference.model_id,'check');
      link.target='_blank';
      link.rel='noopener';
      link.dataset.routerCatalogDetail='';
      link.textContent='模型 API · 连接检查 ↗';
      el.querySelector('.router-target-meta').append(link);
    }
    el.querySelector('[data-field=provider]').value=t.provider;
    el.querySelector('[data-field=deepseek_thinking]').value=t.deepseek_thinking??'enabled';
    el.querySelector('[data-remove]').onclick=()=>{resetCapabilities();el.remove();update();};list.append(el);
  }
  function read(){
    // Disabling the router must still let a user leave an unfinished draft.
    // Keep the last applied targets; the draft remains in the dialog if re-enabled.
    if(!enabled.checked)return {...structuredClone(loaded),enabled:false};
    return {...loaded,enabled:true,seed:seed.value===''?null:Number(seed.value),targets:[...list.children].map(el=>{
    const get=name=>el.querySelector(`[data-field=${name}]`).value.trim();
    const priceFields=['input','output','cached_input'],hasPrice=priceFields.some(k=>get('price_'+k)!=='')||get('price_source');
    if(hasPrice&&(get('price_input')===''||get('price_output')===''||!get('price_source')))throw new Error('自定义报价须同时填写输入、输出单价与来源；留空不等于免费。');
    return {...(el.dataset.note?{note:el.dataset.note}:{}),id:el.dataset.id,weight:Number(get('weight')),provider:get('provider'),model:get('model'),base_url:get('base_url'),...(references.has(el)?{catalog_ref:references.get(el)}:{api_key:get('api_key')}),reasoning:get('reasoning')||null,deepseek_thinking:get('deepseek_thinking')||'enabled',max_output_tokens:Number(get('max_output_tokens')),timeout_s:Number(get('timeout_s')),price:hasPrice?{input:Number(get('price_input')),output:Number(get('price_output')),cached_input:get('price_cached_input')===''?null:Number(get('price_cached_input')),source:get('price_source')}:null};
  })};}
  function legacyConfig(){
    const config=read();
    const {strategy, decision_target_id, decision_fallback, ...weighted}=config;
    return {...weighted,targets:config.targets.filter(target=>!managedCatalogRef(target.catalog_ref))};
  }
  function update(){
    root.querySelector('[data-router=key-storage]').textContent=
      [...list.children].every(card=>references.has(card))?'目录目标的地址、密钥和连接检查由模型 API 管理。'
      : workspaceSession()?.role==='guest'?'旧版直连密钥保存在当前工作区。':'旧版直连密钥由当前服务管理。';
    root.querySelector('[data-router=strategy]').textContent=routerStrategyLabel(loaded.strategy);
    root.querySelector('[data-router=settings]').hidden=!enabled.checked;
    root.querySelectorAll('[data-router=settings] input,[data-router=settings] select').forEach(el=>{
      const inPicker=el.closest('.router-directory-panel');
      if(inPicker){if(!enabled.checked||inPicker.hidden)el.disabled=true;return;}
      el.disabled=!enabled.checked;
    });
    root.querySelector('[data-router=add]').disabled=list.children.length>=16;
    const targets=[...list.children].map(el=>({model:el.querySelector('[data-field=model]').value,base_url:el.querySelector('[data-field=base_url]').value,weight:Number(el.querySelector('[data-field=weight]').value)}));
    const p=routerProbabilities(targets),valid=targets.some(t=>t.weight>0)&&targets.every(t=>Number.isFinite(t.weight)&&t.weight>=0);
    const hasLegacy=[...list.children].some((card,index)=>!references.has(card)&&targets[index].weight>0);
    const legacyCapabilities=root.querySelector('[data-router-legacy-capabilities]');
    if(legacyCapabilities)legacyCapabilities.hidden=!hasLegacy;
    [...list.children].forEach((el,i)=>{
      const weighting=!(loaded.strategy==='priority'||loaded.strategy==='decision_model'&&loaded.decision_fallback==='priority');
      el.querySelector('.router-target-probability').textContent=weighting&&valid
        ? (loaded.strategy==='decision_model'?'回退概率 ':'概率 ')+(p[i]*100).toFixed(2)+'%'
        : targets[i].weight>0?'启用':'停用';
      const address=el.querySelector('[data-field=base_url]').value.trim(),status=el.querySelector('.router-target-connection');
      let configured=false;try{const url=new URL(address);configured=['http:','https:'].includes(url.protocol)&&!!url.hostname;}catch{}
      status.dataset.connection=!address?'missing':configured?'configured':'invalid';
      status.textContent=references.has(el)?'目录连接':!address?'待填写地址':configured?'地址已配置，访问未验证':'地址待修正';
      status.title=address;
      if(references.has(el)){
        el.querySelector('[data-field=base_url]').disabled=true;
        el.querySelector('[data-field=api_key]').disabled=true;
        el.querySelector('[data-field=provider]').disabled=true;
      }
      el.querySelector('[data-field=model]').title=targets[i].model;
      el.querySelector('[data-field-wrap=deepseek_thinking]').hidden=!isDeepSeekTarget(targets[i]);
    });
    root.querySelector('.router-probabilities').textContent=valid
      ? targets.filter(target=>target.weight>0).length+' 个已启用目标'
      : '至少启用一个路由目标';onChange();
    invalidateValidation();
    validateButton.hidden=!hasLegacy;
    validateButton.disabled=validating||!onValidate||!hasLegacy;
  }
  function renderValidation(result){
    renderConnectionResult(validation,result);
  }
  async function validate(){
    if(!onValidate||validating)return null;
    const ticket=validationEpoch.begin();validating=true;
    const label=validateButton.textContent;
    validateButton.disabled=true;validateButton.textContent='验证中…';
    validation.hidden=false;validation.textContent='正在验证 Router 的旧版直连…';
    try{
      const config=legacyConfig();
      if(!config.targets.some(target=>target.weight>0))throw new Error('暂无正权重的旧版直连。');
      const result=await onValidate(config);if(validationEpoch.current(ticket))renderValidation(result);return result;
    }catch(error){if(validationEpoch.current(ticket))renderValidation({ok:false,summary:error.message,checks:[]});return null;}
    finally{validating=false;validateButton.textContent=label;validateButton.disabled=!enabled.checked;}
  }
  function load(config){
    resetCapabilities();
    directory.close();
    const c=config?.targets?config:routerPreset();
    loaded={...structuredClone(c),targets:c.targets.map(({has_api_key,...target})=>structuredClone(target))};
    enabled.checked=!!c.enabled;
    seed.value=c.seed??'';
    list.replaceChildren();
    c.targets.forEach(card);
    update();
  }
  root.querySelector('[data-router=add]').onclick=()=>{
    resetCapabilities();
    card({id:'model_'+crypto.randomUUID().slice(0,8),weight:1,provider:'compatible',model:'',base_url:''});
    update();
  };
  const directory=installRouterCatalogPicker(root.querySelector('.router-buttons'),
    ()=>[...list.children].map(el=>references.get(el)?.model_id||el.dataset.id),
    target=>{resetCapabilities();card(target);update();});
  root.querySelector('a[href="#/routing/model-table"]').addEventListener('click',()=>root.closest('dialog')?.close());
  validateButton.onclick=()=>validate();
  root.addEventListener('invalid',event=>{for(let group=event.target.closest('details');group&&root.contains(group);group=group.parentElement?.closest('details'))group.open=true;},true);
  root.addEventListener('input',update);root.addEventListener('change',update);
  return {read,load,validate,invalidateValidation,enabled:()=>enabled.checked};
}
