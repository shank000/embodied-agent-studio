import {createModelServicePicker} from './model_services.js';
import {checkedLimit,checkedReasoning} from './method_limits.js';
import {capabilityReadNote,capabilitySettingText,documentedReasoning,reasoningSourceLink} from './model_reasoning.js';
import {diagnosticMessage,verifiedModelText} from './model_diagnostics.js';
import {harnessCompatibility,harnessNames,uniLiberoHarness} from './agent_harness.js';
import {LIBERO_AGENT} from './lab_libero_agent.js';
import {catalogModelLink,createCatalogModelPicker,managedCatalogRef} from './catalog_model_picker.js';
import {routerStrategies,routerStrategyLabel} from './model_router.js';

let reasoningListId=0;

const labHarnesses=[['uni_robot_agent','uni-robot-agent'],[uniLiberoHarness,harnessNames[uniLiberoHarness]],['workbench','受限动作决策'],['codex_cli','Codex CLI'],['claude_code','Claude Code'],['kimi_code',harnessNames.kimi_code],['qwen_code',harnessNames.qwen_code],['dsh','dsh'],['strands','Strands'],['http','外部执行服务']];
const robotCliServices=new Map([['kimi_code','kimi'],['qwen_code','qwen']]);
const labPolicies=[['vla','远程 VLA'],['wam','远程世界动作模型'],['lerobot','本地 LeRobot / π 系列'],['smolvla','本地 SmolVLA']];
const labProtocols=[['compatible','Chat Completions'],['openai','Responses'],['anthropic','Messages']];
const qwenRouterProtocols=['compatible'];
const labDirectDefault=()=>({provider:'codex',model:'gpt-6-astra',base_url:'https://api.openai.com/v1',timeout_s:300,max_output_tokens:16384,harness:'uni_robot_agent',harness_mode:'autonomous',reasoning_native:true});
const labTargetDefault=id=>({id,provider:'compatible',model:'',base_url:'https://api.deepseek.com',weight:1,timeout_s:300,max_output_tokens:16384});
const labPolicyDefault=()=>({kind:'vla',model:'',endpoint:'',device:'cpu',horizon:10,dt_s:.05,max_chunks:60,timeout_s:120});
const labNode=(tag,content,cls)=>{const n=document.createElement(tag);if(content!=null)n.textContent=content;if(cls)n.className=cls;return n;};
function labButton(label,handler){const b=labNode('button',label,'secondary');b.type='button';b.addEventListener('click',handler);return b;}
function labField(mount,label,value,options={}){
 const box=labNode('label',null,'lab-method-field'),input=labNode(options.choices?'select':'input');box.append(labNode('span',label),input);mount.append(box);
 if(options.choices)for(const [key,text] of options.choices){const option=labNode('option',text);option.value=key;input.append(option);}
 else input.type=options.type||'text';
 input.value=value==null?'':String(value);input.setAttribute('aria-label',label);
 if(options.key)input.dataset.field=options.key;
 if(options.min!=null)input.min=options.min;if(options.max!=null)input.max=options.max;if(options.step)input.step=options.step;
 if(options.placeholder)input.placeholder=options.placeholder;
 if(options.type==='password'){input.autocomplete='new-password';input.spellcheck=false;}
 return input;
}
function labSection(mount,title,fold=false){
 const section=labNode(fold?'details':'section',null,'lab-config-section');
 section.append(labNode(fold?'summary':'h4',title));
 const grid=labNode('div',null,'lab-config-grid');section.append(grid);mount.append(section);return grid;
}
function labHide(input,hide){input.closest('label').hidden=hide;}
function labNumber(input,label,min,max,integer=true){
 const n=Number(input.value);
 if(!input.value.trim()||!Number.isFinite(n)||(integer&&!Number.isSafeInteger(n))||n<min||n>max)throw Error(label+'的取值无效。');
 return n;
}
function labSecret(mount,label,saved){return labField(mount,label,'',{type:'password',placeholder:saved?'已绑定，留空沿用':'输入密钥',key:'credential'});}
function labMarkSecret(input,scope,watched){
 let identity=scope();
 const change=()=>{if(scope()===identity)return;identity=scope();input.value='';input.placeholder='输入此连接的密钥';};
 for(const field of watched){field.addEventListener('input',change);field.addEventListener('change',change);}
}
function labDirectRateFields(mount,price){
 const fields=labSection(mount,'手动计价（可选）',true),section=fields.parentElement;
 section.dataset.directTokenPrice='';
 const settings={type:'number',min:0,step:'any'};
 const input=labField(fields,'输入（USD / 百万 Token）',price?.input,{...settings,key:'price_input'});
 const output=labField(fields,'输出（USD / 百万 Token）',price?.output,{...settings,key:'price_output'});
 const cached=labField(fields,'缓存命中（USD / 百万 Token，可选）',price?.cached_input,{...settings,key:'price_cached_input'});
 const source=labField(fields,'价目来源或说明',price?.source,{key:'price_source',placeholder:'填写供应商价目链接或报价说明'});
 source.maxLength=500;
 fields.append(labNode('p','按填入的单价估算当前模型的用量费用。留空时使用可匹配的公开价目。','lab-config-helper'));
 return {section,clear(){for(const field of [input,output,cached,source])field.value='';},
  read(){
   const origin=source.value.trim();
   if(![input,output,cached].some(field=>field.value.trim())&&!origin)return null;
   if(!input.value.trim()||!output.value.trim()||!origin)throw Error('手动计价需要同时填写输入、输出单价及价目来源。');
   if(origin.length>500)throw Error('价目来源不可超过 500 个字符。');
   return {input:labNumber(input,'输入单价',0,Number.MAX_VALUE,false),
    output:labNumber(output,'输出单价',0,Number.MAX_VALUE,false),
    cached_input:cached.value.trim()?labNumber(cached,'缓存命中单价',0,Number.MAX_VALUE,false):null,source:origin};
  }};
}
function labConnection(parent,base,{routed=false,saved=false,legacy=false}={}){
 const grid=labNode('div',null,'lab-model-connection lab-config-grid');parent.append(grid);
 const connectionArea=labNode('div',null,'lab-catalog-connection');
 grid.append(connectionArea);
 let reference=managedCatalogRef(base.catalog_ref);
 const manualDisclosure=legacy&&!reference?labNode('details',null,'lab-config-section'):null;
 const manual=labNode('div',null,'lab-config-grid');
 if(manualDisclosure){
  manualDisclosure.append(labNode('summary','旧版连接与密钥'),manual);
  connectionArea.append(manualDisclosure);
 }else connectionArea.append(manual);
 const provider=labField(manual,'连接协议',base.provider||'compatible',{choices:routed?labProtocols:[['codex','Codex 登录'],...labProtocols,['custom','执行服务托管']],key:'provider'});
 const defaultURL=provider.value==='anthropic'?'https://api.anthropic.com':'https://api.openai.com/v1';
 const url=labField(manual,'模型服务地址',base.base_url??defaultURL,{key:'base_url'});
 const model=labField(manual,'模型名称',base.model,{key:'model',placeholder:'填写服务提供的模型名称'});
 const key=labSecret(manual,'模型密钥',saved);
 const picker=manualDisclosure?createModelServicePicker({mount:manual,provider,url,key,model,allowLogin:!routed,allowManaged:!routed}):null;
 const local=labField(connectionArea,'平台登录或托管模型','',{choices:[['','使用模型 API 目录'],['codex','本机 Codex 登录'],['custom','由 HTTP Harness 托管']]});
 const catalogPicker=createCatalogModelPicker({mount:connectionArea,selected:reference,onSelect:useCatalog,
  allowedProviders:routed?labProtocols.map(([id])=>id):null,
  unboundLabel:manualDisclosure?'沿用已有连接':'请选择目录模型'});
 connectionArea.prepend(catalogPicker.root);
 const advanced=labSection(grid,'请求参数',true);
 const timeout=labField(advanced,'单次请求上限（秒）',base.timeout_s??120,{type:'number',min:15,max:600,key:'timeout_s'});
 const tokens=labField(advanced,'单次输出上限（tokens）',base.max_output_tokens??16384,{type:'number',min:512,key:'max_output_tokens'});
 const effort=labField(advanced,'推理强度',base.reasoning,{placeholder:'服务默认',key:'reasoning'});
 const qwenEffort=labNode('p',null,'config-help');advanced.append(qwenEffort);
 let selectedEffort=false,robotCli='';
 const identity=()=>[provider.value,url.value.trim(),model.value.trim()].join('\n');
 const baseIdentity=identity();
 let manualDraft=captureManual(), localDefaults=labDirectDefault();
 let allowedProviders=routed?labProtocols.map(([id])=>id):null,allowsLocal=!routed;
 const tariff=routed?null:labDirectRateFields(grid,base.price);
 let qwenIdentity=baseIdentity,tariffIdentity=baseIdentity,allowTariff=false;
 const suggestions=labNode('datalist');suggestions.id='lab-reasoning-'+(++reasoningListId);
 effort.setAttribute('list',suggestions.id);effort.after(suggestions);
 for(const field of [provider,url,key,model])for(const event of ['input','change'])
  field.addEventListener(event,()=>{
   suggestions.replaceChildren();
   if(tariff&&tariffIdentity!==identity()){tariffIdentity=identity();tariff.clear();}
   if(robotCli==='qwen_code'&&qwenIdentity!==identity()){
    qwenIdentity=identity();effort.value='';selectedEffort=false;
   }
  });
 const thinking=labField(advanced,'DeepSeek 思考模式',base.deepseek_thinking||'enabled',{choices:[['enabled','启用'],['disabled','关闭']]});
 function captureManual(){
  return {provider:provider.value,url:url.value,model:model.value,key:key.value};
 }
 function emitIdentity(){
  const EventType=grid.ownerDocument.defaultView.Event;
  for(const field of [provider,url,model])field.dispatchEvent(new EventType('change',{bubbles:true}));
 }
 function restoreManual(draft){
  provider.value=draft.provider;url.value=draft.url;model.value=draft.model;key.value='';
  emitIdentity();
  key.value=draft.key||'';
 }
 function useCatalog(entry){
  if(!reference)manualDraft=captureManual();
  reference=entry?.reference??null;
  if(entry){
   local.value='';
   restoreManual({provider:entry.provider.provider,url:entry.provider.base_url,model:entry.model.model});
   timeout.value=entry.model.timeout_s??120;
   tokens.value=entry.model.max_output_tokens??16384;
   effort.value=entry.model.reasoning||'';
   thinking.value=entry.model.deepseek_thinking||'enabled';
   selectedEffort=false;
  }else if(manualDisclosure)restoreManual(manualDraft);
  else restoreManual({provider:'codex',url:localDefaults.base_url,model:localDefaults.model});
  sync();
 }
 local.addEventListener('change',()=>{
  const next=local.value;
  reference=null;
  catalogPicker.sync(null);
  if(next==='codex')restoreManual({provider:next,url:localDefaults.base_url,model:localDefaults.model});
  else restoreManual({provider:next,url:'',model:''});
  sync();
 });
 if(!manualDisclosure&&!reference&&['codex','custom'].includes(provider.value))local.value=provider.value;

 function sync(){
  const useLocal=(!allowedProviders||allowedProviders.includes(local.value))&&Boolean(local.value);
  labHide(local,Boolean(manualDisclosure||reference||!allowsLocal));
  if(manualDisclosure)manualDisclosure.hidden=Boolean(reference);
  manual.hidden=Boolean(reference||!manualDisclosure&&!(allowsLocal&&useLocal));
  if(!manualDisclosure){labHide(provider,true);labHide(url,true);}
  labHide(key,Boolean(reference)||['codex','custom'].includes(provider.value));
  provider.disabled=url.disabled=model.disabled=key.disabled=Boolean(reference);
  labHide(tokens,provider.value==='codex');
  labHide(thinking,Boolean(robotCli)||!/deepseek/i.test(url.value));
  const qwen=robotCli==='qwen_code';
  if(tariff)tariff.section.hidden=!allowTariff;
  labHide(effort,qwen);qwenEffort.hidden=!qwen;
  if(qwen)qwenEffort.textContent='推理强度请求值 '+(effort.value.trim()||'服务默认')+'。可使用模型 API 已读取的能力选择服务声明的等级。';
 }
 grid.addEventListener('input',sync);grid.addEventListener('change',sync);sync();
 labMarkSecret(key,()=>[provider.value,url.value,model.value].join('\n'),[provider,url,model]);
 function showCapabilities(report,row){
  if(report.model&&report.model!==model.value.trim()||report.provider&&report.provider!==provider.value){
   row.append(labNode('span','返回的能力与当前模型连接不一致，请重新读取。'));return;
  }
  const qwen=robotCli==='qwen_code';
  const explicit=report.verified===true&&report.metadata_status==='read'&&['service_metadata','deepseek_models_api'].includes(report.source);
  if(qwen&&(!explicit||!Array.isArray(report.levels))){
   row.append(labNode('span','服务未通过能力接口声明可选等级，新的 Qwen Code 方法使用服务默认强度。'));
   if(report.metadata_status!=='read')row.append(labNode('span','可检查模型服务、模型名称及密钥后重新读取。'));
   return;
  }
  const profile=qwen?null:documentedReasoning({provider:provider.value,base_url:url.value,model:model.value.trim()},report);
  const offered=report.levels??profile?.levels;
  const levels=Array.isArray(offered)&&offered.every(v=>typeof v==='string'&&/^[A-Za-z0-9_.-]{1,64}$/.test(v))?[...new Set(offered)]:[];
  suggestions.replaceChildren(...levels.map(value=>{const option=labNode('option');option.value=value;return option;}));
  const setting=capabilitySettingText(report,profile);
  if(setting)row.append(labNode('span',setting));
  if(levels.length){
   const current=effort.value.trim(),defaultLevel=report.default_level??profile?.defaultLevel;
   const choices=[['',levels.includes(defaultLevel)?'服务默认（'+defaultLevel+'）':'服务默认'],...levels.map(level=>[level,level])];
   if(current&&!levels.includes(current)&&!qwen)choices.push([current,'沿用当前值 · '+current]);
   const select=labField(row,'选择推理强度',current,{choices,key:'reasoning_options'});
   if(qwen&&current&&!levels.includes(current)){
    // Let users explicitly reset an archived setting without offering it as
    // an available level for the current service.
    select.selectedIndex=-1;
    row.append(labNode('span','已保存的请求值不在返回的等级中。可选择新的等级，或切换为服务默认。'));
   }
   select.addEventListener('change',()=>{effort.value=select.value;selectedEffort=true;sync();});
  }
  const source=reasoningSourceLink(report,profile);
  if(source){const link=labNode('a',source.label);link.href=source.url;link.target='_blank';link.rel='noopener noreferrer';row.append(link);}
  else if(report.verified&&report.source==='service_metadata')row.append(labNode('span','当前服务元数据'));
  else if(report.verified&&report.source==='codex_models_cache')row.append(labNode('span','本机 Codex 模型目录'));
  const note=capabilityReadNote(report);
  const reportedIssue=report.metadata_status&&report.metadata_status!=='read'||!report.verified&&(!profile||note===report.message);
  if(note&&(!setting||reportedIssue))
   row.append(labNode('span',diagnosticMessage(note)));
  else if(!setting&&!note&&!levels.length)row.append(labNode('span','服务未公布可选的推理强度。'));
 }
 return {root:grid,key,showCapabilities,reference:()=>reference,
   routeIdentity:()=>({provider:provider.value,model:model.value.trim()}),async directoryEntry(){await catalogPicker.load();return catalogPicker.current();},
  destroy(){picker?.destroy();catalogPicker.destroy();},
  setPriceAvailability(value){allowTariff=value;sync();},
  setAllowedProviders(providers){
   allowedProviders=providers;
   catalogPicker.setAllowedProviders(providers);
   picker?.setAllowedProviders(providers);
   for(const option of provider.options)option.disabled=Boolean(providers&&!providers.includes(option.value));
   for(const option of local.options)option.disabled=Boolean(option.value&&providers&&!providers.includes(option.value));
   if(!manualDisclosure&&!reference&&local.value&&providers&&!providers.includes(local.value))local.value='';
   sync();
  },
  setAllowsLocal(value){allowsLocal=value;sync();},
  useCliService(service){
   if(reference||provider.value==='compatible'||!picker)return;
   effort.value='';selectedEffort=false;
   picker.selectService(service);
  },
  setRobotCli(harness){
   if(robotCli===harness)return;
   robotCli=harness;
   if(harness==='qwen_code'){
    qwenIdentity=identity();
    if(base.harness!=='qwen_code'||qwenIdentity!==baseIdentity){
     effort.value='';selectedEffort=false;
    }
   }
   const label=harness==='kimi_code'?'模型响应头等待上限（秒）':'单次请求上限（秒）';
   timeout.closest('label').querySelector('span').textContent=label;
   timeout.setAttribute('aria-label',label);
   sync();
  },
  read({active=true}={}){
  if(!reference&&!manualDisclosure&&!(allowsLocal&&local.value))throw Error('请先从模型 API 目录选择模型。');
  if(active&&allowedProviders&&!allowedProviders.includes(provider.value))throw Error('所选模型的协议与当前执行框架不匹配。');
  if(!model.value.trim())throw Error('请填写模型名称。');
  if(active&&!url.value.trim()&&!['codex','custom'].includes(provider.value))throw Error('请选择模型服务或填写地址。');
  const value={...base,provider:provider.value,model:model.value.trim(),base_url:url.value.trim()||(routed?'':'https://api.openai.com/v1'),timeout_s:checkedLimit('timeout_s',timeout.value),
   max_output_tokens:provider.value==='codex'?(base.max_output_tokens??16384):checkedLimit('max_output_tokens',tokens.value),reasoning:checkedReasoning(effort.value),deepseek_thinking:robotCli?'enabled':thinking.value};
  if(reference)value.catalog_ref=reference;
  else if(managedCatalogRef(base.catalog_ref)||identity()!==baseIdentity)delete value.catalog_ref;
  if(!routed&&(selectedEffort||value.reasoning!==(base.reasoning??null)))value.reasoning_native=true;
  // A configured target tariff belongs to this service and model.
  if(routed&&value.price&&(value.provider!==base.provider||value.model!==base.model||value.base_url!==base.base_url))value.price=null;
  if(tariff){
    delete value.price;
    if(!tariff.section.hidden&&tariffIdentity===identity()){
     const price=tariff.read();if(price)value.price=price;
    }
   }
  return value;
 }};
}

function validateUniReviewer(agent){
 if(agent.harness!=='uni_robot_agent')return;
 const routed=agent.router.enabled;
 const providers=routed?agent.router.targets.filter(target=>target.weight>0).map(target=>target.provider):[agent.provider];
 if(routed){
  if(providers.some(provider=>!['compatible','openai','anthropic'].includes(provider)))throw Error('请选择每个启用路由模型的连接协议。');
  if(providers.includes('anthropic')&&providers.some(provider=>provider!=='anthropic'))
   throw Error('同一路由不能混合 Messages 与 Responses 或 Chat Completions。');
 }
 if(agent.autonomy_actor_enabled&&agent.autonomy_actor_review&&providers.some(provider=>!['compatible','openai'].includes(provider)))
  throw Error('动作复核需要 Responses 或 Chat Completions 模型。请更换模型服务，或关闭执行前复核。');
}

function validateQwenRouterTarget(target,position){
 if(target.weight<=0)return;
 if(!qwenRouterProtocols.includes(target.provider))throw Error(`路由模型 ${position} 需要 Chat Completions 协议。`);
 let endpoint;
 try{endpoint=new URL(target.base_url);}catch{}
 if(!endpoint||endpoint.protocol!=='https:'||endpoint.username||endpoint.password||endpoint.search||endpoint.hash)
  throw Error(`路由模型 ${position} 需要有效的 HTTPS 地址，地址中请勿填写认证信息、查询参数或片段。`);
}

export function createLabMethodEditor({recipe=null,flags={},sourceId=null,onCheck,presetHarness,allowLibero=true,allowQwenRouter=false,allowRouterStrategies=false,allowDirectTokenPrice=false,planProtocol=null}={}){
 const original=structuredClone(recipe||{}),base=original.agent||{...labDirectDefault(),...(presetHarness?{harness:presetHarness}:{})},basePolicy=original.policy||labPolicyDefault();
 const root=labNode('div',null,'lab-config-editor'),setup=labSection(root,'执行方式');
 // Program-composed methods keep their combination contract when a version is derived.
 const modes=[['agent','模型与工具'],['policy','策略模型']];if(original.mode==='hybrid')modes.push(['hybrid','组合决策']);
 const mode=labField(setup,'方法类型',original.mode||'agent',{choices:modes,key:'mode'});
 const harness=labField(setup,'执行框架',base.harness||'uni_robot_agent',{choices:labHarnesses,key:'harness'});
 const liberoHelp=labNode('p','适用于标准 LIBERO / Panda 的平台目录测评。使用单模型 Direct、Panda 末端工具与环境验收。','lab-config-helper');
 setup.append(liberoHelp);
 const execution=labField(setup,'执行模式',base.harness_mode||'autonomous',{choices:[['autonomous','自主工具编排'],['action','受限动作决策']],key:'harness_mode'});
 const route=labField(setup,'请求分配',base.router?.enabled?'router':'direct',{choices:[['direct','单模型直连'],['router','模型路由']],key:'routing'});
 const actor=labField(setup,'动作生成',base.autonomy_actor_enabled?'hybrid':'direct',{choices:[['direct','Direct · 由模型生成动作'],['hybrid','Hybrid · 允许调用 π0.5']],key:'actor_mode'});
 const routingHelp=labNode('p',null,'config-help');
 routingHelp.dataset.routingHelp='true';routingHelp.setAttribute('aria-live','polite');
 setup.append(routingHelp);
 const agentArea=labNode('div'),direct=labSection(agentArea,'模型连接'),directConnection=labConnection(direct,base,{saved:flags.agent_api_key,legacy:Boolean(original.agent)});
 const routed=labSection(agentArea,'路由模型'),targetList=labNode('div',null,'lab-target-list');
 const targets=[],settings=labSection(routed,'请求路由策略');
 const strategy=labField(settings,'选择策略',base.router?.strategy||'weighted',{choices:routerStrategies,key:'router_strategy'});
 const selector=labField(settings,'决策模型','',{choices:[['','请选择']],key:'router_decision_target'});
 const fallback=labField(settings,'决策失败时',base.router?.decision_fallback||'weighted',
   {choices:routerStrategies.filter(([key])=>key!=='decision_model'),key:'router_decision_fallback'});
 const seed=labField(settings,'路由种子',base.router?.seed,{type:'number',min:0,placeholder:'随机',key:'router_seed'});
 const strategyHelp=labNode('p',null,'config-help');
 settings.append(strategyHelp);routed.append(targetList);
 let selectorId=base.router?.decision_target_id||'';
 selector.addEventListener('change',()=>{selectorId=selector.value;});
 function syncRouterControls(){
  const value=strategy.value,decision=value==='decision_model',ordered=value==='priority'||decision&&fallback.value==='priority';
  for(const option of strategy.options)option.disabled=!allowRouterStrategies&&option.value!=='weighted';
  labHide(strategy,!allowRouterStrategies&&!base.router?.strategy);
  labHide(selector,!decision);labHide(fallback,!decision);labHide(seed,ordered);
  const options=[['','请选择已启用的目录模型']];
  targets.forEach((row,i)=>{
   const {provider,model}=row.connection.routeIdentity();
   row.ordinal.textContent='模型 '+(i+1);
   row.up.hidden=row.down.hidden=!ordered;
   row.up.disabled=i===0;row.down.disabled=i===targets.length-1;
   labHide(row.note,!allowRouterStrategies||(!decision&&!row.note.value));
   if(row.connection.reference()&&provider==='compatible'&&Number(row.weight.value)>0&&row.id.value.trim())
    options.push([row.id.value.trim(),model+' · '+row.id.value.trim()]);
  });
  if(options.length!==selector.options.length||options.some(([id,text],index)=>selector.options[index]?.value!==id||selector.options[index]?.textContent!==text)){
   selector.replaceChildren(...options.map(([id,text])=>{const option=labNode('option',text);option.value=id;return option;}));
  }
  selector.value=options.some(([id])=>id===selectorId)?selectorId:'';
  strategyHelp.textContent=decision?'决策模型根据请求特征选目标。决策超时或无法选出有效目标时使用回退策略。'
   :ordered?'按顺序选择第一个启用的目标，权重为 0 表示停用。'
   :'每次模型请求独立抽样，权重为 0 表示停用。';
 }
 function moveTarget(row,direction){
  const index=targets.indexOf(row),other=targets[index+direction];
  if(!other)return;
  [targets[index],targets[index+direction]]=[other,row];
  const [first,second]=direction<0?[row,other]:[other,row];
  targetList.insertBefore(first.card,second.card);
  count();
  (direction<0?row.up:row.down).focus();
 }
 const defaultTarget=id=>({...labTargetDefault(id),...(harness.value==='qwen_code'?{base_url:''}:{})});
 const addTarget=labButton('添加模型',()=>{let i=1;while(targets.some(row=>row.id.value===('model_'+i)))i++;addRow(defaultTarget('model_'+i));});
 function addRow(target){
  const card=labNode('section',null,'lab-router-entry'),head=labNode('div',null,'lab-router-entry-head'),ordinal=labNode('strong');
  const setup=labNode('div',null,'lab-config-grid'),id=labField(setup,'目标标识',target.id,{key:'target_id'}),weight=labField(setup,'权重',target.weight,{type:'number',min:0,step:'any',key:'weight'});
  const note=labField(setup,'适用场景（可选）',target.note,{key:'routing_note',placeholder:'例如：图像较多的请求'});
  note.maxLength=280;
  const row={id,weight,ordinal,note,card};
  row.up=labButton('上移',()=>moveTarget(row,-1));
  row.down=labButton('下移',()=>moveTarget(row,1));
  const controls=labNode('div',null,'lab-method-actions');
  const remove=labButton('移除',()=>{targets.splice(targets.indexOf(row),1);row.connection.destroy();card.remove();count();});
  controls.append(row.up,row.down,remove);
  head.append(ordinal,controls);card.append(head,setup);row.connection=labConnection(card,target,{routed:true,saved:flags.router_api_keys?.[target.id],
    legacy:Boolean(base.router?.targets?.some(existing=>existing.id===target.id))});
  row.connection.setAllowedProviders(harness.value==='qwen_code'?qwenRouterProtocols:labProtocols.map(([protocol])=>protocol));
  labMarkSecret(row.connection.key,()=>id.value,[id]);targets.push(row);targetList.append(card);count();
 }
 function count(){syncRouterControls();addTarget.disabled=targets.length>=16;}
 for(const field of [strategy,fallback])field.addEventListener('change',syncRouterControls);
 for(const event of ['input','change'])targetList.addEventListener(event,syncRouterControls);
 for(const target of base.router?.targets||[])addRow(target);
 routed.append(addTarget);
 const actorFields=labSection(agentArea,'π0.5 动作与复核');
 const actorModel=labField(actorFields,'动作模型',base.autonomy_actor_model??'robodojo-pi05-community',{key:'actor_model'});
 const actorURL=labField(actorFields,'外部 actor 服务（可选）',base.autonomy_actor_url,{key:'actor_url'});
 const review=labField(actorFields,'执行前复核',base.autonomy_actor_review===false?'off':'on',{choices:[['on','通过本方法的模型连接复核'],['off','关闭复核']],key:'actor_review'});
 const device=labField(actorFields,'动作模型设备',base.autonomy_actor_device||'cuda',{choices:[['cuda','GPU'],['cpu','CPU']]});
 const binding=labField(actorFields,'动作接口',base.autonomy_actor_binding||'robodojo_x5_joint',{choices:[['robodojo_x5_joint','X5 关节控制'],['robodojo_pi05','RoboDojo π0.5']]});
 const policyLink=labField(setup,'辅助动作策略',original.mode==='agent'&&original.policy?'on':'off',{choices:[['off','仅使用所选动作接口'],['on','连接辅助策略']],key:'attach_policy'});
 const harnessFields=labSection(agentArea,'外部执行服务');
 const harnessURL=labField(harnessFields,'执行服务地址',base.harness_url,{key:'harness_url'}),harnessKey=labSecret(harnessFields,'执行服务密钥',flags.agent_harness_api_key);
 labMarkSecret(harnessKey,()=>harnessURL.value,[harnessURL]);
 const policyArea=labNode('div'),policyFields=labSection(policyArea,'策略连接');
 const kind=labField(policyFields,'策略类型',basePolicy.kind,{choices:labPolicies,key:'policy_kind'});
 const polModel=labField(policyFields,'策略模型',basePolicy.model,{key:'policy_model'}),endpoint=labField(policyFields,'策略地址',basePolicy.endpoint,{key:'policy_endpoint'});
 const polKey=labSecret(policyFields,'策略密钥',flags.policy_api_key);
 const polDevice=labField(policyFields,'运行设备',basePolicy.device,{choices:[['cpu','CPU'],['cuda','GPU']]});
 const polParams=labSection(policyArea,'动作参数',true);
 const params=[['horizon','单块动作数',1,50,10],['dt_s','动作间隔（秒）',.02,.5,.05],['timeout_s','单次推理上限（秒）',15,600,120],['max_chunks','最大动作块数',1,600,60]].map(([key,label,min,max,def])=>({key,label,min,max,input:labField(polParams,label,basePolicy[key]??def,{type:'number',min,max,step:key==='dt_s'?'.01':'1'})}));
 labMarkSecret(polKey,()=>[kind.value,polModel.value,endpoint.value].join('\n'),[kind,polModel,endpoint]);
 root.append(agentArea,policyArea);
 const toolsGrid=labSection(agentArea,'视觉与决策工具',true),toolList=labNode('div',null,'lab-target-list'),toolRows=[];
 const addTool=labButton('添加工具',()=>appendTool({name:'',model:'',kind:'perception',description:'',endpoint:'',timeout_s:60}));
 toolsGrid.append(toolList,addTool);
 function appendTool(tool){
  const card=labNode('section',null,'lab-router-entry'),grid=labNode('div',null,'lab-config-grid');
  const name=labField(grid,'工具名称',tool.name),kind=labField(grid,'工具类型',tool.kind,{choices:[['perception','视觉感知'],['decision','决策']]});
  const model=labField(grid,'工具模型',tool.model),url=labField(grid,'推理地址',tool.endpoint);
  const description=labField(grid,'用途说明',tool.description),timeout=labField(grid,'工具超时（秒）',tool.timeout_s??60,{type:'number',min:1,max:600});
  const key=labSecret(grid,'工具密钥',flags.tool_api_keys?.[tool.name]);labMarkSecret(key,()=>[name.value,kind.value,model.value,url.value].join(' '),[name,kind,model,url]);
  const row={key,read(){
   const value={name:name.value.trim(),kind:kind.value,model:model.value.trim(),description:description.value.trim(),endpoint:url.value.trim(),timeout_s:labNumber(timeout,'工具超时',1,600)};
   if(!/^[a-z][a-z0-9_]{0,39}$/.test(value.name))throw Error('工具名称须以小写字母开头，可包含数字和下划线。');
   if(!value.model||!value.endpoint||!value.description)throw Error('请填写工具模型、推理地址和用途。');return value;
  }};
  const remove=labButton('移除工具',()=>{toolRows.splice(toolRows.indexOf(row),1);card.remove();addTool.disabled=false;});
  toolRows.push(row);addTool.disabled=toolRows.length>=8;card.append(grid,remove);toolList.append(card);
 }
 for(const tool of base.autonomy_tools||[])appendTool(tool);
 const extras=labSection(root,'决策服务凭据',true),extraKeys=[];
 const decisions=original.decisions?.length?original.decisions:(original.decision?[original.decision]:[]);
 decisions.forEach((d,i)=>extraKeys.push(['decision_api_keys',String(i),labSecret(extras,d.model||'决策模型',flags.decision_api_keys?.[i]||flags.decision_api_key)]));
 let qwenRouterDraft=base.harness==='qwen_code'&&base.router?.enabled===true;
 const qwenProtocolBlocked=planProtocol===LIBERO_AGENT||planProtocol==='official-protocol';
 const qwenCanRoute=()=>allowQwenRouter&&!qwenProtocolBlocked;
 const availableProtocols=()=>['codex','compatible','openai','anthropic','custom']
  .filter(protocol=>!harnessCompatibility(harness.value,protocol)&&(protocol!=='custom'||harness.value==='http'));
 const qwenRouterUnavailable=()=>harness.value==='qwen_code'&&!qwenCanRoute()&&qwenRouterDraft&&route.value==='router';
 function qwenRoutingBlockReason(){
  if(planProtocol===LIBERO_AGENT)return 'LIBERO-Agent 研究协议使用单模型 Qwen Code。模型路由适用于 LIBERO 平台目录评测。';
  if(planProtocol==='official-protocol')return '官方协议使用独立适配器。Qwen Code 模型路由适用于平台目录评测。';
  if(!allowQwenRouter)return '当前工作区的后端尚未启用 Qwen Code 路由。启用后，平台目录评测方法的「请求分配」中可以选择「模型路由」。';
  return '';
 }
 function sync(){
  const isAgent=mode.value!=='policy',uni=harness.value==='uni_robot_agent',libero=harness.value===uniLiberoHarness,robotCli=robotCliServices.has(harness.value);
  const qwen=harness.value==='qwen_code',canRoute=(uni||harness.value==='workbench'||qwen&&qwenCanRoute())&&mode.value==='agent';
  const usesRouter=canRoute&&route.value==='router',usesActor=uni&&actor.value==='hybrid'&&mode.value==='agent';
  if(qwen&&canRoute)qwenRouterDraft=usesRouter;
  labHide(harness,!isAgent);labHide(route,!canRoute);labHide(actor,!uni||mode.value!=='agent');
  labHide(execution,!isAgent||mode.value==='hybrid'||robotCli||libero||['uni_robot_agent','strands','workbench','http'].includes(harness.value));
  liberoHelp.hidden=!isAgent||!libero;
  routingHelp.hidden=!isAgent||!robotCli&&(canRoute||libero);directConnection.setRobotCli(robotCli?harness.value:'');
  directConnection.setPriceAvailability(allowDirectTokenPrice&&isAgent&&!usesRouter);
  directConnection.setAllowedProviders(availableProtocols());
  directConnection.setAllowsLocal(availableProtocols().some(protocol=>['codex','custom'].includes(protocol)));
  const blocked=qwen?qwenRoutingBlockReason():'';
  if(blocked)routingHelp.textContent=blocked;
  else if(qwen&&usesRouter)routingHelp.textContent='平台目录评测中，每次请求按所选策略分配。各目标需使用 HTTPS Chat Completions，并支持图像和工具调用。';
  else if(robotCli)routingHelp.textContent=(qwen?'模型路由适用于平台目录评测。':'当前框架在平台中使用单模型连接。')+
   '请选择支持图像与工具调用的 Chat Completions 模型。';
  else routingHelp.textContent='当前框架在平台中使用单模型连接。';
  for(const option of harness.options)if(robotCliServices.has(option.value)||option.value===uniLiberoHarness)option.disabled=mode.value==='hybrid';
  const liberoOption=harness.querySelector(`option[value="${uniLiberoHarness}"]`);
  liberoOption.hidden=!allowLibero&&!libero;
  liberoOption.disabled||=liberoOption.hidden;
  const auxiliaryAllowed=mode.value==='agent'&&(uni||['codex_cli','claude_code','strands','dsh'].includes(harness.value)&&execution.value==='autonomous');
  labHide(policyLink,!auxiliaryAllowed);
  agentArea.hidden=!isAgent;policyArea.hidden=mode.value==='agent'&&(!auxiliaryAllowed||policyLink.value!=='on')||(mode.value==='hybrid'&&!original.policy);
  toolsGrid.parentElement.hidden=!auxiliaryAllowed;
  direct.parentElement.hidden=usesRouter;routed.parentElement.hidden=!usesRouter;actorFields.parentElement.hidden=!usesActor;harnessFields.parentElement.hidden=harness.value!=='http';
  const remote=['vla','wam'].includes(kind.value);labHide(endpoint,!remote);labHide(polKey,!remote);labHide(polDevice,remote);
  extras.parentElement.hidden=!extraKeys.length||!isAgent;probe.hidden=!isAgent;
  if(usesRouter&&!targets.length)addRow(defaultTarget('model_1'));
  for(const target of targets)target.connection.setAllowedProviders(qwen?qwenRouterProtocols:labProtocols.map(([protocol])=>protocol));
  syncRouterControls();
 }
 async function inspectConnections(action,data){
  const agent=data.recipe.agent;
  const routed=agent.router?.enabled===true;
  const selections=routed?agent.router.targets.filter(model=>model.weight>0).map(model=>({
   snapshot:model,connection:targets.find(row=>row.id.value.trim()===model.id)?.connection,target_id:model.id,
  })):[{snapshot:agent,connection:directConnection}];
  const managed=selections.filter(({snapshot})=>managedCatalogRef(snapshot.catalog_ref));
  if(!managed.length)return onCheck(action,data);
  const evidence=await Promise.all(managed.map(async ({snapshot,connection,target_id})=>{
   const checked=await connection?.directoryEntry();
   const matches=checked&&checked.model.model===snapshot.model&&checked.provider.provider===snapshot.provider&&
    checked.provider.base_url?.replace(/\/$/,'')===snapshot.base_url?.replace(/\/$/,'');
   const identity={model:snapshot.model,provider:snapshot.provider,target_id,catalog_model_id:snapshot.catalog_ref.model_id};
   const capability={...identity,verified:false,metadata_status:'unknown'};
   if(!matches)return action==='connection'?{...identity,status:'warning',message:'当前目录连接与方法记录不同，请在模型 API 核对。'}:
    {...capability,message:'当前目录连接与方法记录不同，请在模型 API 核对。'};
   if(action==='capabilities'){
    const report=checked.model.capability_evidence;
    return report?{...report,...identity}:{...capability,message:'模型 API 尚无能力记录，可前往目录查询。'};
   }
   const report=checked.model.check;
   return report?{...report,...identity}:{...identity,status:'warning',message:'模型 API 尚未保存连接检查结果。'};
  }));
  const legacy=selections.filter(({snapshot})=>!managedCatalogRef(snapshot.catalog_ref));
  if(legacy.length&&routed){
   const {strategy,decision_target_id,decision_fallback,...probeRouter}=agent.router;
   const old=await onCheck(action,{...data,recipe:{...data.recipe,agent:{...agent,router:{
    ...probeRouter,targets:legacy.map(({snapshot})=>snapshot),
   }}}});
   evidence.push(...(old.checks||old.models||[old]));
  }
  return action==='connection'?{checks:evidence,summary:'目录模型使用模型 API 的最近一次检查结果。'}:{models:evidence};
 }
 const probe=labNode('div',null,'lab-config-probe'),result=labNode('div',null,'lab-probe-result');result.setAttribute('aria-live','polite');
 let checkSeq=0;
 const invalidate=event=>{if(!result.contains(event.target)){checkSeq++;result.replaceChildren();}};
 root.addEventListener('input',invalidate);root.addEventListener('change',invalidate);
 for(const [action,label] of [['connection','查看连接状态'],['capabilities','读取模型能力']]){
  const button=labButton(label,async()=>{
   const seq=++checkSeq;
   try{const data=read('连接检查');result.textContent='正在读取…';const report=await inspectConnections(action,data);
    if(seq!==checkSeq)return;
    const items=report.checks||report.models||[report];result.replaceChildren();
    if(report.summary)result.append(labNode('strong',report.summary));
     const routed=data.recipe.agent.router?.enabled;
     const routes=targets.map((target,index)=>({target,index})).filter(({target})=>Number(target.weight.value)>0);
     const reportedIds=new Set(items.map(item=>item.target_id).filter(id=>id!=null));
     const legacy=routes.filter(({target})=>!reportedIds.has(target.id.value.trim()));
     items.forEach(item=>{
      const match=routed?(item.target_id==null?legacy.shift():routes.find(({target})=>target.id.value.trim()===item.target_id)):null;
      const connection=routed?match?.target.connection:directConnection;
      const row=labNode('p'),label=item.label||item.model||'模型';
      row.append(labNode('strong',match?'模型 '+(match.index+1)+' · '+label:label));
      if(action==='capabilities'&&connection)connection.showCapabilities(item,row);
      else if(action==='capabilities')row.append(labNode('span','未能匹配当前路由目标，请重新读取。'));
      else{
       row.append(labNode('span',diagnosticMessage(item.message||'已读取')));
       const actual=verifiedModelText(item);if(actual)row.append(labNode('small',actual));
      }
      if(item.catalog_model_id){
       const link=labNode('a',action==='capabilities'?'去模型 API 查询能力 ↗':'去模型 API 检查连接 ↗');
       link.href=catalogModelLink(item.catalog_model_id,action==='capabilities'?'capabilities':'check');
       link.target='_blank';link.rel='noopener';row.append(link);
      }
      result.append(row);
     });
   }catch(err){if(seq===checkSeq)result.textContent=err.message;}
  });probe.append(button);
 }
 probe.append(result);root.append(probe);
 harness.addEventListener('change',()=>{
  const preset=robotCliServices.get(harness.value);
  if(preset)directConnection.useCliService(preset);
 });
 [mode,harness,route,actor,kind,policyLink,execution].forEach(input=>input.addEventListener('change',sync));sync();
 function read(name){
  const recipe={...original,name,mode:mode.value},credentials={};if(sourceId)recipe.parent_id=sourceId;
  const activeAgent=mode.value!=='policy',usesRouter=activeAgent&&!routed.parentElement.hidden;
  if(activeAgent){
   if(qwenRouterUnavailable())throw Error(qwenRoutingBlockReason());
   let a;
   if(usesRouter){
    if(!targets.length)throw Error('请添加至少一个路由模型。');
    const qwen=harness.value==='qwen_code',seen=new Set();const pool=targets.map(({id,weight,connection,note},index)=>{
     const routeWeight=labNumber(weight,'抽样权重',0,Number.MAX_VALUE,false);
     const target=connection.read({active:routeWeight>0}),key=id.value.trim();
     if(!/^[A-Za-z0-9_-]{1,64}$/.test(key)||seen.has(key))throw Error('路由目标标识须唯一，可使用字母、数字、下划线或短横线。');
      seen.add(key);target.id=key;target.weight=routeWeight;
     if(note.value.trim())target.note=note.value.trim();else delete target.note;
     if(qwen)validateQwenRouterTarget(target,index+1);
     if(!connection.reference()&&connection.key.value)(credentials.router_api_keys||={})[key]=connection.key.value;
     return target;
    });
    const first=pool.find(item=>item.weight>0);if(!first)throw Error('至少一个路由模型的权重须大于零。');
    const {strategy:oldStrategy,decision_target_id:oldSelector,decision_fallback:oldFallback,...savedRouter}=base.router||{};
    const selectedStrategy=strategy.value||'weighted';
    if(!allowRouterStrategies&&selectedStrategy!=='weighted')throw Error('当前工作区暂未启用此路由策略。');
    const router={...savedRouter,enabled:true,targets:pool,seed:seed.value.trim()?labNumber(seed,'路由种子',0,Number.MAX_SAFE_INTEGER):null};
    if(selectedStrategy!=='weighted')router.strategy=selectedStrategy;
    if(selectedStrategy==='decision_model'){
     const chooser=pool.find(target=>target.id===selector.value&&target.weight>0&&target.provider==='compatible'&&managedCatalogRef(target.catalog_ref));
     if(!chooser)throw Error('请选择一个已启用的 Chat Completions 目录目标作为决策模型。');
     router.decision_target_id=chooser.id;
     if(fallback.value==='priority')router.decision_fallback='priority';
    }
    a={...base,router};
    delete a.price;
    delete a.catalog_ref;
    // Archived Router recipes can retain a different direct connection. The
    // gateway selects active targets independently of that saved connection.
    if(qwen||!original.agent?.provider||!original.agent?.model?.trim())
     Object.assign(a,{provider:first.provider,model:first.model,base_url:first.base_url,reasoning:first.reasoning,reasoning_native:true});
   }else{
    a=directConnection.read();a.router={targets:[],seed:null,...base.router,enabled:false};
    if(!directConnection.reference()&&directConnection.key.value&&!['codex','custom'].includes(a.provider))credentials.agent_api_key=directConnection.key.value;
   }
   a.harness=harness.value;
   const robotCli=robotCliServices.has(a.harness);
   a.harness_mode=mode.value==='hybrid'||['workbench','http'].includes(a.harness)?'action':robotCli||['uni_robot_agent',uniLiberoHarness,'strands'].includes(a.harness)?'autonomous':execution.value;
   if(robotCli||a.harness===uniLiberoHarness){
    if(a.harness_mode!=='autonomous')throw Error(harnessNames[a.harness]+' 需要「模型与工具」方法。');
    const mismatch=harnessCompatibility(a.harness,a.provider);
    if(mismatch)throw Error(mismatch);
   }
   a.autonomy_actor_enabled=!actorFields.parentElement.hidden;
   if(a.autonomy_actor_enabled)Object.assign(a,{autonomy_actor_model:actorModel.value.trim(),autonomy_actor_url:actorURL.value.trim(),autonomy_actor_review:review.value==='on',autonomy_actor_device:device.value,autonomy_actor_binding:binding.value});
   validateUniReviewer(a);
   if(a.harness==='http'){a.harness_url=harnessURL.value.trim();if(harnessKey.value)credentials.agent_harness_api_key=harnessKey.value;}
   else{a.harness_url='';a.forward_model_key=false;}
   if(toolsGrid.parentElement.hidden){a.autonomy_tools=[];}
   else{
    const names=new Set();a.autonomy_tools=toolRows.map(row=>{
     const tool=row.read();if(names.has(tool.name))throw Error('工具名称不能重复。');names.add(tool.name);
     if(row.key.value)(credentials.tool_api_keys||={})[tool.name]=row.key.value;return tool;
    });
   }
   a.autonomy_policy_kind=mode.value==='agent'&&!policyArea.hidden?kind.value:null;
   recipe.agent=a;
   for(const [group,id,input] of extraKeys)if(input.value)(credentials[group]||={})[id]=input.value;
  }else recipe.agent=null;
  if(!policyArea.hidden){
   const remote=['vla','wam'].includes(kind.value);
   if(!polModel.value.trim()||(remote&&!endpoint.value.trim()))throw Error('请填写策略模型及其服务地址。');
   const p={...basePolicy,kind:kind.value,model:polModel.value.trim(),endpoint:remote?endpoint.value.trim():'',device:polDevice.value};
   for(const {key,label,min,max,input} of params)p[key]=labNumber(input,label,min,max,key!=='dt_s');
   recipe.policy=p;if(remote&&polKey.value)credentials.policy_api_key=polKey.value;
  }else recipe.policy=null;
  if(mode.value!=='hybrid'){recipe.decision=null;recipe.decisions=[];recipe.decision_strategy='single';}
  return {name,recipe,credentials};
 }
 return {root,read,setLiberoAvailability(value){allowLibero=value;sync();},
  setQwenRouterAvailability(value){if(allowQwenRouter!==value){allowQwenRouter=value;checkSeq++;result.replaceChildren();sync();}},
  setRouterStrategyAvailability(value){if(allowRouterStrategies!==value){allowRouterStrategies=value;syncRouterControls();}},
  setDirectTokenPriceAvailability(value){if(allowDirectTokenPrice!==value){allowDirectTokenPrice=value;checkSeq++;result.replaceChildren();sync();}},
  destroy(){checkSeq++;directConnection.destroy();targets.forEach(t=>t.connection.destroy());}};
}

export function labCredentialEditor(method,onSave){
 const flags=method.credential_flags||{},recipe=method.recipe||{},agent=recipe.agent||{},fields=[];
 const root=labNode('details',null,'lab-config-section'),grid=labNode('div',null,'lab-config-grid');
 root.append(labNode('summary','管理本方法的密钥'),grid);
 function add(group,key,label){const saved=key!=null?flags[group]?.[key]:flags[group];fields.push({group,key,input:labSecret(grid,label,saved)});}
 if(agent.router?.enabled){
  for(const target of agent.router.targets)if(!managedCatalogRef(target.catalog_ref))add('router_api_keys',target.id,target.model+' · '+target.id);
 }else if(agent.provider&&!['codex','custom'].includes(agent.provider)&&!managedCatalogRef(agent.catalog_ref)){
  add('agent_api_key',null,agent.model||'模型服务');
 }
 if(agent.harness==='http')add('agent_harness_api_key',null,'执行服务');
 for(const t of agent.autonomy_tools||[])add('tool_api_keys',t.name,t.name);
 if(['vla','wam'].includes(recipe.policy?.kind))add('policy_api_key',null,recipe.policy.model);
 (recipe.decisions?.length?recipe.decisions:recipe.decision?[recipe.decision]:[]).forEach((d,i)=>add('decision_api_keys',String(i),d.model));
 if(!fields.length){root.hidden=true;return root;}
 const notice=labNode('p');notice.setAttribute('aria-live','polite');
 const save=labButton('更新密钥',async()=>{
  const values={};for(const {group,key,input} of fields)if(input.value){if(key==null)values[group]=input.value;else(values[group]||={})[key]=input.value;}
  if(!Object.keys(values).length){notice.textContent='请先输入要更新的密钥。';return;}
  save.disabled=true;
  try{await onSave(values);for(const {input} of fields)if(input.value){input.value='';input.placeholder='已绑定，留空沿用';}notice.textContent='已更新，可继续使用已有测评计划。';}
  catch(err){notice.textContent=err.message;}finally{save.disabled=false;}
 });root.append(save,notice);return root;
}

export function labMethodOverview(recipe={}){
 const root=labNode('section',null,'lab-config-section'),a=recipe.agent||{},grid=labNode('dl',null,'lab-method-overview');root.append(labNode('h4','执行配置'),grid);
 function fact(label,value){if(value===undefined||value===null||value==='')return;const row=labNode('div');row.append(labNode('dt',label),labNode('dd',String(value)));grid.append(row);}
 if(recipe.mode==='subtask_router'&&recipe.subtask_route){
  const route=recipe.subtask_route,cfg=route.config||{},sub=cfg.subtask||{};
  const stages=Array.isArray(sub.stages)?sub.stages:[],executors=Array.isArray(sub.executors)?sub.executors:[];
  const bindings=route.bindings&&typeof route.bindings==='object'?route.bindings:{};
  fact('路由版本',route.id);
  fact('路由名称',cfg.name||recipe.name);
  fact('分配策略',route.strategy||'declared');
  fact('子任务阶段数',stages.length);
  fact('绑定执行方案',Object.keys(bindings).length?`${Object.keys(bindings).length} 项（${executors.filter(e=>e.enabled).map(e=>e.name||e.id).join(' / ')||'已冻结'}）`:'未绑定');
  if(route.recognizer)fact('阶段识别模型',route.recognizer.name||route.recognizer.model||route.recognizer.id);
  if(sub.maxCost!=null)fact('估算预算上限',`$${sub.maxCost} USD`);
  if(sub.maxLatencyMs!=null)fact('回合墙钟上限',`${sub.maxLatencyMs} ms`);
 }
 if(recipe.agent){
  fact('执行框架',labHarnesses.find(x=>x[0]===a.harness)?.[1]||a.harness);
  if(a.router?.enabled){
   const r=a.router;
   fact('模型分配',routerStrategyLabel(r.strategy));
   if(r.strategy==='decision_model'){
    fact('决策模型',r.targets?.find(target=>target.id===r.decision_target_id)?.model||r.decision_target_id);
    fact('决策回退',routerStrategyLabel(r.decision_fallback));
   }
   for(const [index,target] of (r.targets||[]).entries()){
    const order=r.strategy==='priority'||r.strategy==='decision_model'&&r.decision_fallback==='priority';
    const selection=target.weight<=0?'停用':order?'顺序 '+(index+1):'权重 '+target.weight;
    fact(target.model,selection+' · '+(target.timeout_s??120)+' 秒'+(target.note?' · '+target.note:''));
   }
  }
  else{fact('模型',a.model);fact(a.harness==='kimi_code'?'模型响应头等待上限':'单次请求',(a.timeout_s??120)+' 秒');fact(a.harness==='qwen_code'?'推理强度请求值':'推理强度',a.reasoning||'服务默认');}
  if(!a.router?.enabled&&a.price){
    const {input,output,cached_input,source}=a.price;
    fact('手动单价（USD / 百万 Token）',[['输入',input],['输出',output],['缓存命中',cached_input]].filter(([,value])=>value!=null).map(([part,value])=>part+' '+value).join(' · '));
    fact('价目来源',source);
   }
  if(a.harness===uniLiberoHarness)fact('动作生成','Direct · LIBERO Panda');
  if(a.harness==='uni_robot_agent'){
   fact('动作生成',a.autonomy_actor_enabled?'Hybrid · '+(a.autonomy_actor_model||a.autonomy_actor_url):'Direct');
   if(a.autonomy_actor_enabled)fact('执行前复核',a.autonomy_actor_review===false?'关闭':a.router?.enabled?'按请求路由策略选择复核模型':a.model||'当前模型');
  }
  for(const tool of a.autonomy_tools||[])fact(tool.name,tool.description||tool.model);
 }
 if(recipe.policy){fact('策略类型',labPolicies.find(x=>x[0]===recipe.policy.kind)?.[1]);fact('策略模型',recipe.policy.model);fact('策略服务',recipe.policy.endpoint);}
 for(const decision of recipe.decisions?.length?recipe.decisions:recipe.decision?[recipe.decision]:[])fact('决策模型',decision.model);
 return root;
}

export function createLabOfficialAdapters(mount,onChange){
 const add=labButton('添加适配声明',()=>{const method=selected.find(m=>m.id===picker.value);if(!method)return;addMethod(method);refresh(selected,engine);onChange();});
 const picker=labField(mount,'对应的测评方法','',{choices:[]}),rows=labNode('div',null,'lab-target-list'),note=labNode('p');
 const drafts=new Map();let selected=[],engine='';
 mount.append(add,note,rows);
 function addMethod(method){
  const box=labNode('section',null,'lab-router-entry'),heading=labNode('div',null,'lab-router-entry-head');
  const key=engine+'/'+method.id;
  heading.append(labNode('strong',method.name),labButton('移除',()=>{drafts.delete(key);box.remove();refresh(selected,engine);onChange();}));
  const grid=labNode('div',null,'lab-config-grid');
  const policy=labField(grid,'官方策略名称','',{placeholder:'已安装的策略名称'});
  const address=labField(grid,'策略主机','127.0.0.1'),port=labField(grid,'服务端口',9999,{type:'number',min:1,max:65535});
  const action=labField(grid,'动作类型','ee',{choices:[['ee','末端位姿'],['joint','关节控制']]});labHide(action,engine!=='robodojo');
  const declaration=labField(grid,'适配说明','',{placeholder:'说明此策略如何接收观察并输出动作'});declaration.maxLength=600;
  box.append(heading,grid);rows.append(box);grid.addEventListener('input',onChange);
  drafts.set(key,{box,policy,address,port,action,declaration});
 }
 function refresh(methods,backend){
  selected=methods;engine=backend;const choices=methods.filter(m=>!drafts.has(backend+'/'+m.id));
  const label=methods.length?'所选方法均已添加适配声明。':'请先选择要测评的方法。';
  note.textContent=choices.length?'':label;note.hidden=!!choices.length;
  const before=picker.value;picker.replaceChildren();
  for(const m of choices){const opt=labNode('option',m.name);opt.value=m.id;picker.append(opt);}
  if(choices.some(m=>m.id===before))picker.value=before;
  labHide(picker,!choices.length);add.hidden=!choices.length;
  const keys=new Set(methods.map(m=>backend+'/'+m.id));
  for(const [key,{box}] of drafts)box.hidden=!keys.has(key);
 }
 function read(ids,backend){
  const value={};
  for(const id of ids){
   const entry=drafts.get(backend+'/'+id);if(!entry)continue;
   const name=entry.policy.value.trim(),addr=entry.address.value.trim(),desc=entry.declaration.value.trim();
   if(!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(name))throw Error('策略名称须以字母开头，可包含字母、数字或下划线。');
   if(!addr||!desc)throw Error('请填写策略主机和适配说明。');
   value[id]={policy_name:name,policy_host:addr,policy_port:labNumber(entry.port,'策略端口',1,65535),action_type:entry.action.value,declaration:desc};
  }
  return value;
 }
 return {refresh,read};
}


