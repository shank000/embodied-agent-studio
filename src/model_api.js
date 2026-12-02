import {blankCatalog, capabilities, catalogFetch, formatTime, protocols, providerPresets, roleDefinitions, toCatalog, validateEndpoint} from './model_api_data.js';
import {icon} from './model_api_icons.js';

export function parseModelApiRoute(hash){
  const raw=String(hash).replace(/^#\/?/,'');
  if(raw!=='model-api'&&!raw.startsWith('model-api/'))return null;
  const full=raw.slice('model-api'.length+1)||'models', [path,query='']=full.split(/\?(.*)/s,2);
  try{
    const [section,id,view,...tail]=path.split('/').map(decodeURIComponent);
    if(tail.length||[id,view].some(segment=>segment&&!/^[\w.:-]{1,160}$/.test(segment)))return {section:'invalid',full,params:new URLSearchParams()};
    return {section,id,view,params:new URLSearchParams(query),path,full};
  }catch{return {section:'invalid',full,params:new URLSearchParams()};}
}

export function installModelApi(doc=document,{request=catalogFetch}={}){
  const root=doc.getElementById('model-api-view');
  if(!root||root.dataset.installed)return;
  root.dataset.installed='ready';
  const win=doc.defaultView;
  root.innerHTML=`<div class="page-location"><a id="model-api-page-back" class="back-link" hidden></a><nav id="model-api-breadcrumbs" aria-label="面包屑"></nav></div>
    <header class="page-heading"><div class="heading-copy"><h2 id="model-api-page-title" tabindex="-1">模型 API</h2><p id="model-api-page-description"></p></div><div id="model-api-page-actions" class="heading-actions"></div></header>
    <nav id="model-api-section-nav" class="section-nav" aria-label="模型 API 导航" hidden></nav>
    <div id="model-api-page-content"></div>
    <dialog id="model-api-confirm-dialog" class="confirm-dialog" aria-labelledby="model-api-confirm-title">
      <div class="confirm-heading"><h3 id="model-api-confirm-title"></h3></div><p id="model-api-confirm-content"></p>
      <div class="confirm-actions"><button type="button" class="button" data-action="close-confirm">取消</button><button type="button" id="model-api-confirm-button" class="button primary" data-action="confirm">确认</button></div>
    </dialog><div id="model-api-toast" class="toast" role="status" hidden></div>`;
const $=selector=>root.querySelector(selector);

const e=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=value=>Number.isFinite(value)?value.toLocaleString('zh-CN'):'—';

const itemPath=(section,id,view='')=>`${section}/${encodeURIComponent(id)}${view?'/'+view:''}`;
const titles={models:'模型连接',providers:'服务商',roles:'角色分配',logs:'调用记录'};
const PAGE_SIZE=5;
let data=blankCatalog(),route,confirmAction,toastTimer;
const selected=new Set(),checking=new Set(),drafts=new Map();
let loaded=false, loading, loadError, saving=false, methodSources=null, methodLoadError=null, methodsLoading=false, adoptionResult=null;
let providerReturn=null;
const listLocations=restoreListLocations();
function restoreListLocations(){
  const locations={models:'models',providers:'providers',roles:'roles',logs:'logs'};
  try{const saved=JSON.parse(win.sessionStorage.getItem('tieract:model-api:list-locations')||'{}');for(const key of Object.keys(locations)){const value=saved?.[key];if(typeof value==='string'&&value.length<2048&&(value===key||value.startsWith(key+'?')))locations[key]=value;}}catch{}
  return locations;
}
function rememberListLocation(){if(!route.id&&Object.hasOwn(titles,route.section)){listLocations[route.section]=route.full;try{win.sessionStorage.setItem('tieract:model-api:list-locations',JSON.stringify(listLocations));}catch{}}}
const modelFor=id=>data.models.find(m=>m.id===id);
const providerFor=id=>data.providers.find(p=>p.id===id);
const rolesFor=id=>roleDefinitions.filter(r=>data.roles[r.id]===id);
const statusOf=m=>!m.enabled?'disabled':checking.has(m.id)?'testing':m.status;
const statusNames={ready:'可用',pending:'待检查',error:'连接异常',disabled:'已停用',testing:'检查中'};
const status=m=>`<span class="status ${e(statusOf(m))}">${statusNames[statusOf(m)]||'待检查'}</span>`;
const providerIcon=p=>`<span class="provider-icon ${e(p?.color||'slate')}" aria-hidden="true">${e(p?.initial||'S')}</span>`;
const chips=caps=>`<div class="chips">${caps.map(c=>`<span class="chip ${e(c)}">${e(capabilities[c]||c)}</span>`).join('')}</div>`;
const link=(path,label,cls='text-link',symbol='')=>`<a class="${cls}" href="#/model-api/${e(path)}">${symbol?icon(symbol):''}${label}</a>`;
const button=(action,label,{id='',primary=false,disabled=false,symbol='',extra=''}={})=>`<button class="button ${primary?'primary':''}" data-action="${action}" ${id?`data-id="${e(id)}"`:''} ${disabled?'disabled':''} ${extra}>${symbol?icon(symbol):''}${label}</button>`;

function toast(message){clearTimeout(toastTimer);$('#model-api-toast').innerHTML=icon('check')+`<span>${e(message)}</span>`;$('#model-api-toast').hidden=false;toastTimer=setTimeout(()=>$('#model-api-toast').hidden=true,3200);}
function parseRoute(){return parseModelApiRoute(win.location.hash);}
function navigate(path,{replace=false,capture=true,focus=!replace}={}){
  if(capture)captureDraft();
  doc.dispatchEvent(new win.CustomEvent('tieract:navigate',{detail:{path:'model-api/'+path,replace,focus,keepPosition:replace}}));
}
async function loadCatalog({refresh=false}={}){
  if(loading)return loading;
  if(loaded&&!refresh)return;
  loading=(async()=>{
    try{
      data=toCatalog(await request('/catalog'));loaded=true;loadError='';
      for(const item of selected)if(!modelFor(item))selected.delete(item);
    }catch(error){loadError=error.message;}
  })();
  await loading;
  loading=null;
}
async function saveAction(send,apply,{refresh=true}={}){
  if(saving)return;
  const origin=route.full, submit=$('form button[type=submit]');
  saving=true;
  if(submit)submit.disabled=true;
  try{
    const result=await send();
    if(refresh)await loadCatalog({refresh:true});
    if(parseRoute()?.full===origin){
      if(loadError&&refresh){renderPage();toast('操作已完成，请重新读取工作区目录。');}
      else apply(result);
    }
  }catch(error){
    if(parseRoute()?.full===origin)formError(error.message);
  }finally{
    saving=false;
    if(submit)submit.disabled=false;
  }
}
function updateQuery(changes){const params=new URLSearchParams(route.params);for(const[key,value]of Object.entries(changes)){if(value)params.set(key,value);else params.delete(key);}const query=params.toString();navigate(route.path+(query?'?'+query:''),{replace:true,focus:false});}
function setPage({title,description='',actions='',crumbs=[],back='',backLabel='返回列表',root:primary=false}){
  $('#model-api-page-title').textContent=title;$('#model-api-page-description').textContent=description;$('#model-api-page-description').hidden=!description;$('#model-api-page-actions').innerHTML=actions;
  $('#model-api-page-back').hidden=!back;$('#model-api-page-back').href=`#/model-api/${back}`;$('#model-api-page-back').innerHTML=icon('chevron-left')+e(backLabel);
  $('#model-api-breadcrumbs').innerHTML=[{label:'模型 API',path:'models'},...crumbs].map((c,i)=>`${i?'<span class="crumb-separator">/</span>':''}${c.path?link(c.path,e(c.label),'crumb-link'):`<span aria-current="page">${e(c.label)}</span>`}`).join('');
  $('#model-api-section-nav').hidden=!primary;$('#model-api-section-nav').innerHTML=Object.entries(titles).map(([path,label])=>`<a href="#/model-api/${path}" ${route.section===path?'class="active" aria-current="page"':''}>${label}</a>`).join('');
  root.classList.toggle('secondary-page',!primary);$('#model-api-page-content').innerHTML='';
}
function empty(message,path,label){return `<div class="empty">${icon('search')}<h2>${e(message)}</h2>${path?link(path,e(label),'button'):''}</div>`;}
function notFound(){setPage({title:'页面不存在',back:'models',backLabel:'返回模型列表',crumbs:[{label:'页面不存在'}]});$('#model-api-page-content').innerHTML=empty('该记录已删除或地址无效。','models','查看模型列表');}
function pagination(total,page,scope='page'){const pages=Math.max(1,Math.ceil(total/PAGE_SIZE));return `<div class="table-footer"><span>${total?`显示 ${(page-1)*PAGE_SIZE+1}–${Math.min(page*PAGE_SIZE,total)}，共 ${total} 条`:'暂无记录'}</span><div class="pagination"><span>每页 ${PAGE_SIZE} 条</span><button class="icon-button" data-action="page" data-page="${page-1}" data-scope="${scope}" aria-label="上一页" ${page<=1?'disabled':''}>${icon('chevron-left')}</button><span class="page-label">${page} / ${pages}</span><button class="icon-button" data-action="page" data-page="${page+1}" data-scope="${scope}" aria-label="下一页" ${page>=pages?'disabled':''}>${icon('chevron-right')}</button></div></div>`;}
function currentPage(total,key='page'){return Math.max(1,Math.min(Math.trunc(Number(route.params.get(key)))||1,Math.max(1,Math.ceil(total/PAGE_SIZE))));}
function modelIdentity(m){return `<div class="model-identity">${providerIcon(providerFor(m.providerId))}<div><div class="model-name">${link(itemPath('models',m.id),e(m.name),'model-link')}${m.id===data.defaultModel?'<span class="default-badge">默认</span>':''}</div><code>${e(m.model)}</code></div></div>`;}
function filteredModels(){const q=(route.params.get('q')||'').toLowerCase(),p=route.params.get('provider'),s=route.params.get('status');return data.models.filter(m=>(!q||`${m.name} ${m.model} ${providerFor(m.providerId)?.name}`.toLowerCase().includes(q))&&(!p||m.providerId===p)&&(!s||(s==='disabled'?!m.enabled:m.enabled&&m.status===s)));}
function modelRows(models){return models.map(m=>`<tr class="${selected.has(m.id)?'selected':''}"><td class="check-cell"><input type="checkbox" data-select="${e(m.id)}" aria-label="选择 ${e(m.name)}" ${selected.has(m.id)?'checked':''}></td><td>${modelIdentity(m)}</td><td>${link(itemPath('providers',m.providerId),e(providerFor(m.providerId)?.name),'neutral-link')}</td><td class="cap-cell">${chips(m.caps)}</td><td>${status(m)}</td><td class="actions-cell">${link(itemPath('models',m.id),'详情 '+icon('chevron-right'),'text-link')}</td></tr>`).join('');}
function renderModelList(){
  setPage({title:'模型连接',description:'选择一个模型，进入详情查看连接、参数和使用情况。',root:true,crumbs:[{label:'模型连接'}],actions:button('export','导出配置',{symbol:'download'})+link('models/new','添加模型','button primary','plus')});
  const models=filteredModels(),page=currentPage(models.length),visible=models.slice((page-1)*PAGE_SIZE,page*PAGE_SIZE),ready=data.models.filter(m=>m.enabled&&m.status==='ready').length,error=data.models.filter(m=>m.enabled&&m.status==='error').length;
  $('#model-api-page-content').innerHTML=`<div class="list-summary"><div><strong>${data.models.length}</strong> 个模型<span class="summary-separator"></span><span class="status ready">${ready} 个可用</span>${error?link('models?status=error',`${error} 个连接异常`,'status error'):''}</div><span class="quiet">点击模型名称查看详情</span></div><section class="panel"><div class="toolbar"><div class="filters"><label class="search">${icon('search')}<input type="search" id="model-api-model-search" aria-label="搜索模型" placeholder="搜索模型名称或 ID" value="${e(route.params.get('q')||'')}"></label><select id="model-api-provider-filter" aria-label="按服务商筛选"><option value="">全部服务商</option>${data.providers.map(p=>`<option value="${e(p.id)}" ${route.params.get('provider')===p.id?'selected':''}>${e(p.name)}</option>`).join('')}</select><select id="model-api-status-filter" aria-label="按状态筛选"><option value="">全部状态</option>${Object.entries(statusNames).filter(([id])=>id!=='testing').map(([id,name])=>`<option value="${id}" ${route.params.get('status')===id?'selected':''}>${name}</option>`).join('')}</select></div>${button('batch-check','批量检查',{symbol:'pulse',disabled:checking.size>0||!models.some(m=>m.enabled)})}</div><div id="model-api-selection-bar" class="selection-bar" ${selected.size?'':'hidden'}><span>已选择 ${selected.size} 个模型</span><button class="text-button" data-action="check-selected">检查所选</button><button class="text-button" data-action="clear-selection">取消选择</button></div><div class="table-scroll"><table class="models-table"><thead><tr><th class="check-cell"><input type="checkbox" id="model-api-select-all" aria-label="选择当前页模型" ${visible.length&&visible.every(m=>selected.has(m.id))?'checked':''} ${!visible.length?'disabled':''}></th><th>模型名称 / ID</th><th>服务商</th><th class="cap-cell">能力</th><th>状态</th><th class="actions-cell">操作</th></tr></thead><tbody id="model-api-model-rows">${modelRows(visible)}</tbody></table></div>${!models.length?empty('没有找到匹配的模型。','models','清除筛选'):''}${pagination(models.length,page)}</section>`;
  $('#model-api-select-all').indeterminate=visible.some(m=>selected.has(m.id))&&!visible.every(m=>selected.has(m.id));
}
function detailNav(section,id,items,active){return `<nav class="detail-nav" aria-label="详情导航">${items.map(([view,label,symbol])=>link(itemPath(section,id,view),icon(symbol)+`<span>${label}</span>`+icon('chevron-right'),`detail-nav-link ${view===active?'active':''}`)).join('')}</nav>`;}
function modelNav(id,active=''){return detailNav('models',id,[['','概览','cpu'],['edit','基本连接','edit'],['capabilities','能力与用途','layers'],['inference','推理参数','workflow'],['check','连接检查','pulse'],['logs','调用记录','chart'],['manage','管理连接','server'],['adopt','采用模型','workflow']],active);}
function providerNav(id,active=''){return detailNav('providers',id,[['','概览','server'],['edit','连接配置','edit'],['auth','认证设置','key'],['models','关联模型','cpu']],active);}
function detailLayout(nav,content){$('#model-api-page-content').innerHTML=`<div class="detail-layout">${nav}<div class="detail-main">${content}</div></div>`;}
function modelPageHeader(m,viewLabel='',actions=''){setPage({title:m.name,description:`${providerFor(m.providerId)?.name||''} / ${m.model}`,actions,back:listLocations.models,backLabel:'返回模型列表',crumbs:[{label:'模型连接',path:listLocations.models},{label:m.name,path:viewLabel?itemPath('models',m.id):''},...(viewLabel?[{label:viewLabel}]:[])]});}
function propertyList(rows){return `<dl class="property-list">${rows.map(([label,value])=>`<div><dt>${label}</dt><dd>${value}</dd></div>`).join('')}</dl>`;}
function renderModelOverview(m){
  modelPageHeader(m,'',link(itemPath('models',m.id,'check'),'检查连接','button','pulse')+link(itemPath('models',m.id,'adopt'),'采用模型','button primary','workflow'));
  detailLayout(modelNav(m.id),`<section class="panel section-card"><div class="section-heading"><h2>模型概览</h2>${status(m)}</div>${propertyList([['服务商',link(itemPath('providers',m.providerId),e(providerFor(m.providerId)?.name))],['模型 ID',`<code>${e(m.model)}</code>`],['模型能力',chips(m.caps)],['角色分配',rolesFor(m.id).length?rolesFor(m.id).map(r=>link(itemPath('roles',r.id),r.en)).join(' · '):'<span class="muted">未分配</span>'],['默认模型',m.id===data.defaultModel?'目录默认推荐':button('set-default','设为默认',{id:m.id,disabled:!m.enabled||m.status!=='ready'})]])}${m.note?`<div class="note"><span>备注</span><p>${e(m.note)}</p></div>`:''}</section><div class="compact-check ${e(m.status)}"><div>${icon(m.status==='error'?'warning':'pulse')}<span>${m.status==='error'?e(m.error||'连接检查未通过'):m.checked?`最近检查 ${e(m.checked)} · ${m.latency?num(m.latency)+' ms':'未获得响应'}`:'尚未检查连接'}</span></div>${link(itemPath('models',m.id,'check'),'查看检查 '+icon('arrow-right'))}</div>`);
}
function draftKey(kind,id){return `${kind}:${id||'new'}`;}
function getModelDraft(id){
  const key=draftKey('model',id);
  if(!drafts.has(key)){
    const current=modelFor(id);
    drafts.set(key,current?structuredClone(current):{
      name:'',model:'',providerId:data.providers[0]?.id||'',caps:['text','tools'],
      output:16384,timeout:120,reasoning:null,reasoning_native:true,deepseek_thinking:'enabled',note:'',
    });
  }
  return drafts.get(key);
}
function getProviderDraft(id){
  const key=draftKey('provider',id);
  if(!drafts.has(key)){
    const current=providerFor(id);
    drafts.set(key,current?structuredClone(current):{...providerPresets.at(-1),name:''});
  }
  return drafts.get(key);
}
function captureDraft(){
  const form=$('#model-api-edit-form');
  if(!form||form.querySelector("[name=apiKey]"))return;
  const kind=form.dataset.kind,id=form.dataset.id||undefined,values=new win.FormData(form);
  const draft=kind==='model'?getModelDraft(id):getProviderDraft(id);
  for(const [key,value] of values){
    if(['apiKey','caps','reasoning_native'].includes(key))continue;
    draft[key]=['output','timeout'].includes(key)?Number(value):String(value);
  }
  if(form.querySelector('[name="caps"]'))draft.caps=values.getAll('caps');
  if(form.querySelector('[name="reasoning_native"]'))draft.reasoning_native=values.has('reasoning_native');
}
function field(label,name,value,{required=false,type='text',placeholder='',hint='',min,max,step,maxlength=120}={}){return `<label class="field"><span>${label}${required?'<b aria-hidden="true">*</b>':''}</span><input name="${name}" aria-label="${label}" value="${e(value)}" type="${type}" ${required?'required':''} ${placeholder?`placeholder="${e(placeholder)}"`:''} ${min!==undefined?`min="${min}"`:''} ${max!==undefined?`max="${max}"`:''} ${step?`step="${step}"`:''} maxlength="${maxlength}" ${hint?`aria-describedby="model-api-hint-${name}"`:''}>${hint?`<small id="model-api-hint-${name}">${e(hint)}</small>`:''}</label>`;}
function formCard({kind,id='',heading,body,submit='保存修改',action='save-model',cancel,footer=''}){return `<form id="model-api-edit-form" class="panel form-card" data-kind="${kind}" data-id="${e(id)}" data-submit="${action}"><div class="form-heading"><h2>${heading}</h2><span class="muted">${id?'修改配置':'填写当前步骤'}</span></div><div class="form-body">${body}<div id="model-api-form-error" class="form-error" role="alert" hidden></div></div><div class="form-footer"><div>${footer}</div><div><a href="#/model-api/${e(cancel)}" class="button" data-discard="${e(draftKey(kind,id))}">取消</a><button class="button primary" type="submit">${submit}</button></div></div></form>`;}
function stepper(section,active,labels){return `<nav class="stepper" aria-label="添加步骤">${labels.map(([view,label],i)=>link(`${section}/new${view?'/'+view:''}`,`<span>${i+1}</span>${label}`,active===view?'current':'')).join('')}</nav>`;}
function modelBasicFields(m){return `<label class="field"><span>服务商 <b aria-hidden="true">*</b></span><select name="providerId" aria-label="模型服务商" required>${data.providers.map(p=>`<option value="${e(p.id)}" ${p.id===m.providerId?'selected':''}>${e(p.name)}</option>`).join('')}</select><small>${link('providers/new?from=model','新增服务商')}</small></label><div class="field-row">${field('显示名称','name',m.name,{required:true,placeholder:'例如：视觉主模型'})}${field('模型 ID','model',m.model,{required:true,placeholder:'填写服务商提供的模型 ID',maxlength:120})}</div><div class="endpoint-line">${icon('globe')}<code id="model-api-provider-endpoint">${e(providerFor(m.providerId)?.url||'请选择服务商')}</code></div>`;}
function modelCapabilityFields(m){return `<fieldset class="capability-fields"><legend>模型能力 <b aria-hidden="true">*</b></legend><div class="check-group">${Object.entries(capabilities).map(([key,label])=>`<label class="check-label"><input type="checkbox" name="caps" value="${key}" ${m.caps.includes(key)?'checked':''}>${label}</label>`).join('')}</div><p>这些字段是目录声明。模型能力证据和连接检查结果独立显示。</p></fieldset><label class="field"><span>用途备注</span><textarea name="note" maxlength="500" rows="3" placeholder="记录模型用途或实验说明">${e(m.note)}</textarea></label>`;}
function renderNewModel(){
  const view=route.view==='capabilities'?'capabilities':'',m=getModelDraft();
  setPage({title:'添加模型',description:'先连接服务商，再配置模型能力。',back:listLocations.models,backLabel:'返回模型列表',crumbs:[{label:'模型连接',path:listLocations.models},{label:'添加模型'}]});
  $('#model-api-page-content').innerHTML=`<div class="form-page">${stepper('models',view,[['','基本连接'],['capabilities','能力与用途']])}${formCard({kind:'model',heading:view?'能力与用途':'基本连接',body:view?modelCapabilityFields(m):modelBasicFields(m),action:view?'save-model':'next-model',submit:view?'创建模型':'下一步',cancel:listLocations.models,footer:view?link('models/new',icon('chevron-left')+'上一步'):''})}<p class="page-note">推理参数使用默认值，创建后可进入“推理参数”单独调整。</p></div>`;
}
const selectOptions=(name,options,value)=>`<select name="${name}">${options.map(([id,label])=>`<option value="${e(id)}" ${value===id?'selected':''}>${e(label)}</option>`).join('')}</select>`;
const disclosedCapabilities=m=>m.capability_evidence?.result||m.capability_evidence?.evidence||m.capability_evidence;
const optionIds=entries=>Array.isArray(entries)
  ?[...new Set(entries.map(option=>typeof option==='string'?option:option?.id||option?.value).filter(Boolean))]
  :[];
function capabilityEvidence(m){
  const ev=disclosedCapabilities(m);
  if(!ev)return '<p class="field-note">尚未读取服务能力。</p>';
  const rows=[
    ['推理支持',ev.reasoning_supported===true?'支持':ev.reasoning_supported===false?'未声明支持':'未知'],
    ['推理等级',e(optionIds(ev.levels).join('、')||'未提供')],
    ['默认等级',e(ev.default_level||'未提供')],
    ['Thinking 模式',e(optionIds(ev.thinking_modes).join('、')||'未提供')],
    ['查询来源',e(ev.source||ev.evidence_source||'未提供')],
  ];
  return propertyList(rows)+(ev.message?`<p class="field-note">${e(ev.message)}</p>`:'');
}
function inferenceFields(d,m){
  const evidence=disclosedCapabilities(m);
  const levels=optionIds(evidence?.levels);
  const options=[['','采用模型默认'],...levels.map(level=>[level,level])];
  if(d.reasoning&&!options.some(([id])=>id===d.reasoning))options.push([d.reasoning,d.reasoning+' · 当前保存']);
  const reasoning=levels.length
    ?`<label class="field"><span>推理强度</span>${selectOptions('reasoning',options,d.reasoning||'')}</label>`
    :field('推理强度','reasoning',d.reasoning,{placeholder:'留空采用服务默认值',maxlength:64,hint:'能力页可查询服务公布的等级。'});
  return `<div class="field-row">${field('最大输出 Token','output',d.output,{type:'number',min:512,max:262144,required:true})}
    ${field('单次请求超时（秒）','timeout',d.timeout,{type:'number',min:15,max:600,required:true})}</div>
    <div class="field-row">${reasoning}
    <label class="field"><span>DeepSeek Thinking</span>${selectOptions('deepseek_thinking',[['enabled','启用'],['disabled','停用']],d.deepseek_thinking||'enabled')}</label></div>
    <label class="check-label"><input name="reasoning_native" type="checkbox" ${d.reasoning_native?'checked':''}>使用服务原生推理参数</label>
    <p class="field-note">运行前由采用目标的 Harness 校验适用性。</p>`;
}
function renderModelEdit(m,view='edit'){
  const title={edit:'基本连接',capabilities:'能力与用途',inference:'推理参数'}[view];
  modelPageHeader(m,title);
  const d=getModelDraft(m.id);
  const body=view==='inference'?inferenceFields(d,m):view==='capabilities'?modelCapabilityFields(d):modelBasicFields(d);
  const evidence=view==='capabilities'?`<section class="panel section-card catalog-result">
    <div class="section-heading"><h3>服务能力证据</h3>${button('discover-capabilities','查询能力',{id:m.id,disabled:!m.enabled})}</div>
    ${capabilityEvidence(m)}</section>`:'';
  detailLayout(modelNav(m.id,view),formCard({kind:'model',id:m.id,heading:title,body,action:'save-model',cancel:itemPath('models',m.id)})+evidence);
}
function checkDetails(check){
  if(!check)return '<p class="page-note">尚未检查连接。</p>';
  return propertyList([['探测结果',statusBadge(check.status)],['检查时间',e(formatTime(check.checked_at))],
    ['耗时',check.elapsed_ms==null?'未记录':num(check.elapsed_ms)+' ms'],
    ['HTTP 状态',e(check.http_status??'未记录')],['探测推理',check.inference_verified?'已验证':'未验证'],
    ['消息',e(check.message||'无附加消息')]]);
}
function statusBadge(status){
  return `<span class="status ${e(status)}">${e(({ok:'通过',warning:'提醒',error:'失败',skipped:'略过'})[status]||statusNames[status]||'状态未知')}</span>`;
}
function renderModelCheck(m){
  modelPageHeader(m,'连接检查');
  detailLayout(modelNav(m.id,'check'),`<section class="panel section-card">
    <div class="section-heading"><h3>连接检查</h3>${status(m)}</div>
    ${checkDetails(m.check)}
    <p class="page-note">检查走当前工作区的探测服务，可能产生少量模型用量。</p>
    <div class="catalog-actions">${button('check-model','运行检查',{id:m.id,primary:true,disabled:!m.enabled||checking.has(m.id),symbol:'pulse'})}
    ${link(itemPath('models',m.id,'logs'),'查看检查与用量记录','button')}</div>
  </section>`);
}
function renderModelManage(m){
  modelPageHeader(m,'管理连接');
  const row=(title,description,action)=>`<div class="management-row"><div><h3>${title}</h3><p>${description}</p></div>${action}</div>`;
  detailLayout(modelNav(m.id,'manage'),`<section class="panel section-card"><div class="section-heading"><h2>管理连接</h2></div>${row('复制模型配置','保留连接与推理参数，为另一组实验创建配置。',button('clone','复制配置',{id:m.id,symbol:'copy'}))}${row(m.enabled?'停用连接':'启用连接',m.enabled?'停用后，新运行将无法使用此目录连接。已经保存的结果可继续查看。':'启用后需要重新检查连接。',button('toggle-enabled',m.enabled?'停用':'启用',{id:m.id}))}${row('删除模型','删除目录连接，已有运行与冻结方法仍可查看。',button('delete-model','删除模型',{id:m.id,extra:'data-danger="true"'}))}</section>`);
}

function renderProviderList(){
  setPage({title:'服务商',description:'集中管理服务连接，模型共用同一服务商配置。',root:true,crumbs:[{label:'服务商'}],actions:link('providers/new','添加服务商','button primary','plus')});
  const page=currentPage(data.providers.length),providers=data.providers.slice((page-1)*PAGE_SIZE,page*PAGE_SIZE);
  $('#model-api-page-content').innerHTML=`<div class="list-summary"><span><strong>${data.providers.length}</strong> 个服务商</span><span class="quiet">地址与密钥设置在服务商详情中管理</span></div><section class="panel"><div class="table-scroll"><table class="provider-table"><thead><tr><th>服务商</th><th>API 协议</th><th>认证</th><th>关联模型</th><th class="actions-cell">操作</th></tr></thead><tbody>${providers.map(p=>`<tr><td><div class="model-identity">${providerIcon(p)}<div>${link(itemPath('providers',p.id),e(p.name),'model-link')}<small>${e(p.region)}</small></div></div></td><td>${e(protocols[p.protocol])}</td><td><span class="muted">${p.hasKey?'已配置':'未配置'}</span></td><td>${data.models.filter(m=>m.providerId===p.id).length} 个模型</td><td class="actions-cell">${link(itemPath('providers',p.id),'管理 '+icon('chevron-right'))}</td></tr>`).join('')}</tbody></table></div>${!providers.length?empty('暂无服务商。','providers/new','添加服务商'):''}${pagination(data.providers.length,page)}</section>`;
}
function providerPageHeader(p,label='',actions=''){setPage({title:p.name,description:`${p.region} / ${protocols[p.protocol]}`,actions,back:listLocations.providers,backLabel:'返回服务商列表',crumbs:[{label:'服务商',path:listLocations.providers},{label:p.name,path:label?itemPath('providers',p.id):''},...(label?[{label}]:[])]});}
function renderProviderOverview(p){
  providerPageHeader(p,'',link(itemPath('providers',p.id,'edit'),'编辑连接','button primary','edit'));
  detailLayout(providerNav(p.id),`<section class="panel section-card"><div class="section-heading"><h2>服务商概览</h2><span class="quiet">工作区私有</span></div>${propertyList([['服务地址',`<code>${e(p.url)}</code>`],['API 协议',e(protocols[p.protocol])],['地域 / 说明',e(p.region)],['密钥状态',`${p.hasKey?'已配置':'未配置'} ${link(itemPath('providers',p.id,'auth'),'管理认证')}`],['关联模型',link(itemPath('providers',p.id,'models'),`${data.models.filter(m=>m.providerId===p.id).length} 个模型 ${icon('chevron-right')}`)]])}</section>`);
}
function providerConnectionFields(p){
  const regions=providerPresets.find(preset=>preset.type===p.type)?.regions||[];
  const regional=regions.length?`<label class="field"><span>官方服务地域</span><select name="connection_region" aria-label="官方服务地域"><option value="">自定义地址</option>${regions.map(region=>`<option value="${e(region.id)}" ${p.url===region.url?'selected':''}>${e(region.label)}</option>`).join('')}</select></label>`:'';
  return `<div class="field-row"><label class="field"><span>服务类型</span><select name="type" aria-label="服务类型">${providerPresets.map(s=>`<option value="${s.type}" ${p.type===s.type?'selected':''}>${s.name}</option>`).join('')}</select></label>${field('连接名称','name',p.name,{required:true})}</div><div class="field-row"><label class="field"><span>API 协议</span><select name="protocol" aria-label="API 协议">${Object.entries(protocols).map(([key,label])=>`<option value="${key}" ${p.protocol===key?'selected':''}>${label}</option>`).join('')}</select></label>${regional||field('地域 / 说明','region',p.region,{placeholder:'例如：北京',maxlength:80})}</div>${field('Base URL','url',p.url,{required:true,type:'url',placeholder:'https://api.example.com/v1',maxlength:1000,hint:'填写服务接口根地址。'})}`;}
function providerAuthFields(p,isNew){
  const actions=isNew?'':`<div class="catalog-actions">
    ${button('bind-workbench','复用当前工作台密钥',{id:p.id,symbol:'key',extra:'type="button"'})}
    ${p.hasKey?button('clear-credential','清除已保存密钥',{id:p.id,extra:'type="button" data-danger="true"'}):''}
  </div>`;
  return `<div class="credential-note">${icon('lock')}<div><strong>${p.hasKey?'已配置 API Key':'API Key 未配置'}</strong>
    <p>密钥仅在当前工作区保存。工作台密钥可用于协议和地址一致的连接。</p></div></div>
    <label class="field"><span>API Key ${isNew?'<small>可选</small>':''}</span>
    <input name="apiKey" type="password" aria-label="API Key" autocomplete="new-password" placeholder="${p.hasKey?'填写新密钥以替换':'输入服务商密钥'}" maxlength="4096"></label>${actions}`;
}
function renderProviderEdit(p){
  const isNew=!p,auth=route.view==='auth',d=getProviderDraft(p?.id),cancel=isNew?(providerReturn||listLocations.providers):itemPath('providers',p.id);
  if(isNew)setPage({title:'添加服务商',description:'先填写服务地址，再设置认证信息。',back:cancel,backLabel:providerReturn?'返回模型配置':'返回服务商列表',crumbs:[{label:'服务商',path:listLocations.providers},{label:'添加服务商'}]});else providerPageHeader(p,auth?'认证设置':'连接配置');
  const content=formCard({kind:'provider',id:p?.id,heading:auth?'认证信息':'连接配置',body:auth?providerAuthFields(d,isNew):providerConnectionFields(d),submit:isNew?(auth?'创建服务商':'下一步'):'保存修改',action:isNew&&!auth?'next-provider':'save-provider',cancel,footer:isNew&&auth?link('providers/new',icon('chevron-left')+'上一步'):''});
  if(isNew)$('#model-api-page-content').innerHTML=`<div class="form-page">${stepper('providers',auth?'auth':'',[['','服务地址'],['auth','认证信息']])}${content}</div>`;
  else detailLayout(providerNav(p.id,auth?'auth':'edit'),content);
}
function renderProviderModels(p){
  providerPageHeader(p,'关联模型',link(`models/new?provider=${encodeURIComponent(p.id)}`,'添加模型','button primary','plus'));
  const models=data.models.filter(m=>m.providerId===p.id),page=currentPage(models.length);
  detailLayout(providerNav(p.id,'models'),`<section class="panel"><div class="section-heading padded"><h2>关联模型</h2><span class="muted">共 ${models.length} 个</span></div><div class="related-models">${models.slice((page-1)*PAGE_SIZE,page*PAGE_SIZE).map(m=>`<div class="related-row">${modelIdentity(m)}${status(m)}${link(itemPath('models',m.id),'查看 '+icon('chevron-right'))}</div>`).join('')||empty('还没有关联模型。',`models/new?provider=${encodeURIComponent(p.id)}`,'添加模型')}</div>${pagination(models.length,page)}</section>`);
}
function eligible(m,r){return !!m&&m.enabled&&m.status==='ready'&&r.required.every(c=>m.caps.includes(c));}
function renderRoleList(){
  setPage({title:'角色分配',description:'查看研究流程的模型分工，进入单个角色进行配置。',root:true,crumbs:[{label:'角色分配'}]});
  $('#model-api-page-content').innerHTML=`<section class="panel role-list">${roleDefinitions.map(r=>{const m=modelFor(data.roles[r.id]);return `<a class="role-list-row" href="#/model-api/${itemPath('roles',r.id)}"><div class="role-title"><span class="role-symbol">${icon(r.icon)}</span><div><h2>${r.name}<span>${r.en}</span></h2><p>${r.description}</p></div></div><div class="role-assignment"><span>${m?e(m.name):'尚未分配'}</span>${m?status(m):'<span class="muted">选择默认模型</span>'}</div><span class="row-go">配置 ${icon('chevron-right')}</span></a>`;}).join('')}</section>`;
}
function renderRole(r){
  const assigned=modelFor(data.roles[r.id]),options=data.models.filter(m=>eligible(m,r));
  setPage({title:`${r.name} · ${r.en}`,description:r.description,back:'roles',backLabel:'返回角色列表',crumbs:[{label:'角色分配',path:'roles'},{label:r.name}]});
  $('#model-api-page-content').innerHTML=`<div class="form-page"><form id="model-api-role-form" class="panel form-card" data-role="${r.id}"><div class="form-heading"><h2>选择默认模型</h2><span class="role-symbol small">${icon(r.icon)}</span></div><div class="form-body"><div class="requirement"><span>此角色需要</span>${chips(r.required)}</div><label class="field"><span>默认模型</span><select name="model" aria-label="默认模型"><option value="">暂不分配</option>${assigned&&!options.includes(assigned)?`<option value="${e(assigned.id)}" selected>${e(assigned.name)} · 当前不可用</option>`:''}${options.map(m=>`<option value="${e(m.id)}" ${assigned?.id===m.id?'selected':''}>${e(m.name)} · ${e(providerFor(m.providerId)?.name)}</option>`).join('')}</select><small>仅列出已启用、连接可用且能力匹配的模型。</small></label><div id="model-api-role-selection">${roleSelection(assigned)}</div><div id="model-api-form-error" class="form-error" role="alert" hidden></div></div><div class="form-footer"><span class="muted">${options.length} 个模型符合要求</span><div>${link('roles','取消','button')}<button class="button primary" type="submit">保存角色配置</button></div></div></form></div>`;
}
function roleSelection(m){return m?`<div class="selected-model">${providerIcon(providerFor(m.providerId))}<div><strong>${e(m.name)}</strong><code>${e(m.model)}</code></div>${status(m)}</div>`:'<div class="selected-model muted">此角色暂不指定默认模型。</div>';}
const adoptionDestinations={workbench:'工作台',router:'Router 目标',method:'派生测评方法'};
async function loadMethodSources({force=false}={}){
  if(methodsLoading||(!force&&methodSources&&methodSources.length))return;
  methodsLoading=true;
  methodLoadError='';
  try{
    const result=await request('/api/lab/methods',{external:true});
    methodSources=(result.methods||[]).filter(m=>['agent','hybrid'].includes(m.mode)&&m.model&&safeId(m.id));
  }catch(error){methodLoadError=error.message;}
  finally{
    methodsLoading=false;
    if(parseRoute()?.view==='adopt'&&parseRoute().params.get('destination')==='method')renderPage();
  }
}
function renderAdoption(m){
  const selectedDestination=route.params.get('destination');
  const destination=Object.hasOwn(adoptionDestinations,selectedDestination)?selectedDestination:'workbench';
  const path=itemPath('models',m.id,'adopt');
  modelPageHeader(m,'采用模型');
  const descriptions={
    workbench:'将此连接和参数应用到当前工作台。工作台仍使用已选择的执行框架和 Router 设置。',
    router:'将此连接作为一个加权目标加入工作台 Router。是否启用 Router 由工作台设置决定。',
    method:'从所选方法派生一个新版本。采用的连接用于方法主模型，已有 Router 目标按所选版本保留。',
  };
  const choices=destination==='router'
    ?field('目标权重','weight','',{type:'number',required:true,min:0.0001,max:100000,step:'any'})
    :destination==='method'
      ?`<label class="field"><span>来源方法版本</span><select name="method_id" required aria-label="来源方法版本">
          <option value="">${methodSources?'请选择来源方法':'正在读取方法…'}</option>${(methodSources||[]).map(m=>`<option value="${e(m.id)}">${e(m.name)} · ${e(m.model)}${Array.isArray(m.router)&&m.router.length?' · Router 已启用':''}</option>`).join('')}
        </select></label>${field('新方法名称','name','',{placeholder:'可选，默认使用来源方法与模型名称',maxlength:120})}
        ${methodLoadError?`<p class="form-error" role="alert">${e(methodLoadError)}</p>${button('reload-methods','重新读取方法',{extra:'type="button"'})}`:''}
        ${methodSources&&!methodSources.length?`<p class="page-note">当前工作区暂无可派生的模型测评方法。</p>${button('reload-methods','重新读取方法',{extra:'type="button"'})}`:''}`
      :'';
  const completed=adoptionResult?.destination===destination&&adoptionResult?.model_id===m.id?adoptionResult:null;
  const canAdopt=m.enabled&&(destination!=='method'||methodSources?.length);
  detailLayout(modelNav(m.id,'adopt'),`<section class="panel section-card">
    <div class="section-heading"><h2>采用模型</h2>${status(m)}</div>
    <nav class="choice-tabs" aria-label="设置目标">${Object.entries(adoptionDestinations).map(([key,label])=>`<a href="#/model-api/${e(path)}?destination=${key}" class="button ${key===destination?'current':''}" ${key===destination?'aria-current="page"':''}>${label}</a>`).join('')}</nav>
    <form id="model-api-adopt-form" data-id="${e(m.id)}" data-destination="${destination}">
      <p class="page-note">${descriptions[destination]}</p>${choices}
      <div id="model-api-form-error" class="form-error" role="alert" hidden></div>
      <div class="catalog-actions"><button class="button primary" type="submit" ${canAdopt?'':'disabled'}>${destination==='method'?'创建派生方法':destination==='router'?'添加 Router 目标':'应用到工作台'}</button></div>
    </form>
    ${completed?`<div class="credential-note" role="status">${icon('check')}<div><strong>${destination==='router'?'Router 目标已添加':destination==='method'?'已创建派生方法':'工作台连接已更新'}</strong><p>${completed.router_enabled?'当前配置已启用 Router。':destination==='router'?'当前 Router 尚未启用，可前往工作台设置。':''}</p>
      ${destination==='method'&&safeId(completed.method?.id)?`<a class="text-link" href="#/lab/method/${e(completed.method.id)}">打开派生方法 ${icon('arrow-right')}</a>`:'<a class="text-link" href="#/workspace">打开工作台</a>'}</div></div>`:''}
  </section>`);
}
function renderHelp(){
  setPage({title:'模型 API 使用说明',description:'按对象进入详情，每一页只处理当前步骤。',back:'models',backLabel:'返回模型列表',crumbs:[{label:'使用说明'}]});
  $('#model-api-page-content').innerHTML=`<div class="form-page"><section class="panel section-card"><div class="section-heading"><h2>设置路径</h2></div>
    <ol class="help-list"><li>服务商 → 连接配置与认证设置</li><li>模型连接 → 配置参数与检查连接</li><li>选择采用方式 → 工作台、Router 或测评方法</li></ol>
    <div class="catalog-actions">${button('export','导出目录配置',{symbol:'download'})}</div></section></div>`;
}
const safeId=id=>typeof id==='string'&&/^[\w.:-]{1,160}$/.test(id);
let archive=null,archiveError='',archiveLoading=false,usageState=null;
const isUsageRoute=r=>r?.params?.get('source')==='run'&&(
  r.section==='logs'||r.section==='models'&&r.view==='logs');
async function loadUsage(){
  const current=parseRoute(),run=current?.params.get('run');
  if(!isUsageRoute(current))return;
  const pending=[];
  if(!archive&&!archiveError&&!archiveLoading){
    archiveLoading=true;
    pending.push(request('/api/runs?limit=100',{external:true}).then(rows=>{
      archive=Array.isArray(rows)?rows.filter(row=>safeId(row.run_id)):[];
    }).catch(error=>{archiveError=error.message;}).finally(()=>{archiveLoading=false;}));
  }
  if(safeId(run)&&usageState?.id!==run){
    const state={id:run,report:null,error:'',loading:true};
    usageState=state;
    pending.push(request('/api/lab/runs/'+encodeURIComponent(run)+'/usage',{external:true}).then(report=>{
      state.report=report;
    }).catch(error=>{state.error=error.message;}).finally(()=>{state.loading=false;}));
  }
  if(pending.length){
    await Promise.all(pending);
    if(isUsageRoute(parseRoute()))renderPage();
  }
}
function logSourceNav(path,active){
  return `<nav class="choice-tabs" aria-label="记录来源">
    ${link(path,'连接检查','button '+(active==='check'?'current':''))}
    ${link(path+'?source=run','历史用量','button '+(active==='run'?'current':''))}
  </nav>`;
}
function logsTable(logs,backPath){
  const page=currentPage(logs.length);
  return `<section class="panel"><div class="toolbar"><span class="muted">共 ${logs.length} 条连接检查</span>
    <select id="model-api-log-filter" aria-label="按检查结果筛选"><option value="">全部结果</option>${[['ok','通过'],['warning','提醒'],['error','失败']].map(([value,label])=>`<option value="${value}" ${route.params.get('result')===value?'selected':''}>${label}</option>`).join('')}</select></div>
    <div class="table-scroll"><table class="logs-table"><thead><tr><th>时间</th><th>模型 / 服务商</th><th>耗时</th><th>结果</th><th class="actions-cell">操作</th></tr></thead><tbody>
      ${logs.slice((page-1)*PAGE_SIZE,page*PAGE_SIZE).map(l=>`<tr><td>${e(l.time)}</td><td>${e(l.modelName)}<small>${e(l.providerName)}</small></td>
        <td>${l.latency==null?'未记录':num(l.latency)+' ms'}</td><td>${statusBadge(l.status)}${l.stale?'<small>旧版配置</small>':''}</td>
        <td class="actions-cell">${link(itemPath('logs',l.id)+'?from='+encodeURIComponent(backPath),'详情 '+icon('chevron-right'))}</td></tr>`).join('')}</tbody></table></div>
      ${!logs.length?empty('暂无匹配的连接检查。'):''}${pagination(logs.length,page)}</section>`;
}
function recordedCalls(report,m){
  const scopes=[
    ...(report?.rounds||[]).flatMap(row=>(row.calls||[]).map(call=>({call,round:row.round}))),
    ...(report?.session_calls||[]).map(call=>({call,round:null})),
    ...(report?.preparation_calls||[]).map(call=>({call,round:0})),
  ];
  return scopes.filter(({call})=>!m||call.catalog_ref?.model_id===m.id);
}
const readTokens=(call,field,alternate)=>call.usage?.[field]??call.usage?.[alternate]??call[field];
const tokenText=value=>Number.isFinite(value)&&value>=0?num(value):'未记录';
const callStatus=call=>({running:'进行中',interrupted:'已中断',complete:'已返回',returned:'已返回',error:'失败',failed:'失败',cancelled:'已取消',timeout:'超时'}[call.status]||'未记录');
const callScope=(call,round)=>round>0?'第 '+round+' 轮':round===0?'准备阶段':call.usage_scope==='harness_session'?'Harness 会话':'轮次未记录';
function expenseText(cost){
  const available=cost?.excluded_from_total
    ?cost?.known_reference_amount_usd??cost?.reference_amount_usd
    :cost?.known_amount_usd??cost?.amount_usd;
  if(!Number.isFinite(available))return '未记录';
  const amount=available.toLocaleString('en-US',{maximumFractionDigits:8,minimumFractionDigits:2});
  return (cost.excluded_from_total?'参考 USD ':'USD ')+amount;
}
function renderRunLogs(m){
  const run=route.params.get('run'),up=run&&usageState?.id===run?usageState:null;
  const candidates=archive||[];
  const task=candidates.find(row=>row.run_id===run)?.task;
  const runList=`<div class="toolbar archive-toolbar"><label class="field"><span>选择历史运行</span>
    <select id="model-api-run-filter" aria-label="选择历史运行"><option value="">${archiveLoading?'正在读取历史运行…':'请选择运行'}</option>
      ${safeId(run)&&!candidates.some(row=>row.run_id===run)?`<option selected value="${e(run)}">${e(run)}</option>`:''}
      ${candidates.map(row=>`<option value="${e(row.run_id)}" ${row.run_id===run?'selected':''}>${e(row.display_name||row.run_id)}</option>`).join('')}
    </select></label><div class="catalog-actions">${button('reload-usage','刷新')}
      <a class="text-link" href="#/logs">查看完整历史运行 ${icon('arrow-right')}</a></div></div>`;
  if(archiveError&&!run)return runList+`<p class="form-error" role="alert">${e(archiveError)}</p>`;
  if(!run)return runList+`<p class="page-note">${m?'选择运行核对目录模型的身份引用。':'选择一份历史运行，查看原始记录中的调用和用量。'}</p>`;
  if(!safeId(run))return runList+empty('运行标识无效。');
  if(!up||up.loading)return runList+'<p class="page-note" role="status">正在读取运行用量…</p>';
  if(up.error)return runList+`<p class="form-error" role="alert">${e(up.error)}</p>`;
  const calls=recordedCalls(up.report,m),selectedCall=route.params.get('call');
  const focusCall=selectedCall===null?null:calls.find(({call},index)=>(call.call_id||String(index))===selectedCall);
  const context=`<p class="page-note">${m?'仅列出日志中可核验为此目录连接的请求。':'目录引用由运行日志中的冻结配置与实际调用匹配验证。'}
    <a class="text-link" href="#/logs/run/${encodeURIComponent(run)}/usage">查看该运行的用量分析 ${icon('arrow-right')}</a></p>`;
  if(selectedCall!==null){
    const params=new URLSearchParams(route.params);
    params.delete('call');
    const back=route.path+'?'+params.toString();
    if(!focusCall)return runList+context+empty('找不到这条调用记录。',back,'返回调用列表');
    const {call,round}=focusCall,ref=call.catalog_ref;
    return runList+context+`<section class="panel section-card"><div class="section-heading"><h2>调用详情</h2>${link(back,'返回本次运行的调用')}</div>
      ${propertyList([['解析模型',e(call.routing?.resolved_model||call.model||'未记录')],['请求模型',e(call.requested_model||call.model||'未记录')],
        ['关联任务',e(task||'未记录')],['Router 目标',e(call.probability_router?.target_id||'未记录')],['调用范围',e(callScope(call,round))],['结果',e(callStatus(call))],
        ['请求耗时',Number.isFinite(call.inference_s)?num(call.inference_s)+' 秒':'未记录'],['开始时间',e(formatTime(call.started_at))],['结束时间',e(formatTime(call.ended_at||call.response_at))],
        ['输入 / 输出 / 总 Token',[readTokens(call,'input_tokens','prompt_tokens'),readTokens(call,'output_tokens','completion_tokens'),readTokens(call,'total_tokens')].map(tokenText).join(' / ')],
        ['记录费用',e(expenseText(call.cost))],['目录归属',ref?e('目录修订 '+ref.revision+' · 服务商修订 '+ref.provider_revision):'未关联目录']])}
      ${round>0?`<a class="text-link" href="#/logs/run/${encodeURIComponent(run)}/execution/round/${round}">打开第 ${round} 轮执行记录 ${icon('arrow-right')}</a>`:''}
    </section>`;
  }
  const page=currentPage(calls.length),pageStart=(page-1)*PAGE_SIZE;
  return runList+context+`<section class="panel"><div class="table-scroll"><table class="logs-table"><thead><tr>
    <th>模型 / 轮次</th><th>结果</th><th>总 Token</th><th>记录费用</th><th class="actions-cell">操作</th></tr></thead><tbody>
    ${calls.slice(pageStart,pageStart+PAGE_SIZE).map(({call,round},index)=>{
      const params=new URLSearchParams(route.params);
      params.set('call',call.call_id||String(index+pageStart));
      return `<tr><td>${e(call.model||call.requested_model||'未记录')}<small>${e(callScope(call,round))} · ${call.catalog_ref?'已关联目录':'未关联目录'}</small></td>
        <td>${e(callStatus(call))}</td><td>${tokenText(readTokens(call,'total_tokens'))}</td><td>${e(expenseText(call.cost))}</td>
        <td class="actions-cell">${link(route.path+'?'+params.toString(),'详情 '+icon('chevron-right'))}</td></tr>`;
    }).join('')}</tbody></table></div>
    ${!calls.length?empty(m?'该运行没有匹配此目录模型的调用证据。':'该运行没有已归档的调用用量。'):''}${pagination(calls.length,page)}</section>`;
}
function renderLogs(m){
  const source=isUsageRoute(route)?'run':'check',result=route.params.get('result');
  const path=m?itemPath('models',m.id,'logs'):'logs';
  const logs=data.logs.filter(l=>(!m||l.modelId===m.id)&&(!result||l.status===result));
  const content=logSourceNav(path,source)+(source==='run'?renderRunLogs(m):logsTable(logs,route.full));
  if(m){
    modelPageHeader(m,'调用记录');
    detailLayout(modelNav(m.id,'logs'),content);
  }else{
    setPage({title:'调用记录',description:'查看连接检查和模型运行用量。',root:true,crumbs:[{label:'调用记录'}]});
    $('#model-api-page-content').innerHTML=content;
  }
}
function renderLog(l){
  const from=route.params.get('from');
  const back=from&&/^(models\/[^/?]+\/logs|logs)(\?|$)/.test(from)?from:listLocations.logs;
  const m=modelFor(l.modelId);
  setPage({title:'连接检查详情',description:l.modelName+' / '+l.time,back,backLabel:'返回调用记录',
    crumbs:[{label:'调用记录',path:back},{label:'连接检查详情'}]});
  $('#model-api-page-content').innerHTML=`<div class="form-page"><section class="panel section-card"><div class="section-heading"><h2>检查结果</h2>
      ${statusBadge(l.status)}</div>${propertyList([
        ['模型',m?link(itemPath('models',m.id),e(l.modelName)):e(l.modelName)],
        ['服务商',e(l.providerName)],['时间',e(l.time)+'（北京时间）'],['响应耗时',l.latency==null?'未记录':num(l.latency)+' ms'],
        ['HTTP 状态',e(l.httpStatus??'未记录')],['探测推理',l.inferenceVerified?'已验证':'未验证'],
        ['配置版本',l.stale?'旧版配置':'当前配置'],
      ])}${l.message?`<div class="page-note">${e(l.message)}</div>`:''}</section></div>`;
}

function renderPage(){
  route=parseRoute();
  if(!route)return;
  if(route.section==='invalid')return notFound();
  rememberListLocation();
  if(loadError||!loaded){
    setPage({title:'模型 API',crumbs:[]});
    $('#model-api-page-content').innerHTML=loadError
      ? `<div class="panel section-card"><p class="form-error" role="alert">${e(loadError)}</p>${button('reload-catalog','重新读取')}</div>`
      : '<p class="page-note" role="status">正在读取当前工作区目录…</p>';
    return;
  }
  if(route.section==='models'){
    if(!route.id)return renderModelList();
    if(route.id==='new'){
      if(route.view&&!['capabilities'].includes(route.view))return notFound();
      if(route.params.get('provider')&&providerFor(route.params.get('provider'))&&!drafts.has(draftKey('model')))getModelDraft().providerId=route.params.get('provider');
      return renderNewModel();
    }
    const m=modelFor(route.id);if(!m)return notFound();
    if(!route.view)return renderModelOverview(m);
    if(['edit','capabilities','inference'].includes(route.view))return renderModelEdit(m,route.view);
    if(route.view==='check')return renderModelCheck(m);
    if(route.view==='logs')return renderLogs(m);
    if(route.view==='manage')return renderModelManage(m);
    if(route.view==='adopt')return renderAdoption(m);
  }else if(route.section==='providers'){
    if(!route.id)return renderProviderList();
    if(route.id==='new')return !route.view||route.view==='auth'?renderProviderEdit():notFound();
    const p=providerFor(route.id);if(!p)return notFound();
    if(!route.view)return renderProviderOverview(p);
    if(['edit','auth'].includes(route.view))return renderProviderEdit(p);
    if(route.view==='models')return renderProviderModels(p);
  }else if(route.section==='roles'){
    if(!route.id)return renderRoleList();
    const r=roleDefinitions.find(r=>r.id===route.id);if(r&&!route.view)return renderRole(r);
  }else if(route.section==='logs'){
    if(!route.id)return renderLogs();
    const l=data.logs.find(l=>l.id===route.id);if(l&&!route.view)return renderLog(l);
  }else if(route.section==='help')return renderHelp();
  notFound();
}
function formError(message){const node=$('#model-api-form-error');if(node){node.textContent=message;node.hidden=false;node.scrollIntoView({block:'nearest'});}else toast(message);}
function modelBasicsValid(d,id){
  if(!d.name.trim()||!d.model.trim())return '请填写显示名称和模型 ID。';
  if(!/^[\w./:-]{1,120}$/.test(d.model.trim()))return '模型 ID 只支持字母、数字及 . _ / : -。';
  if(!providerFor(d.providerId))return '请先选择服务商。';
  if(data.models.some(m=>m.id!==id&&m.name===d.name.trim()))return '显示名称已存在。';
  return '';
}
function providerValid(d,id){
  if(!d.name.trim())return '请填写连接名称。';
  if(data.providers.some(p=>p.id!==id&&p.name===d.name.trim()))return '服务商名称已存在。';
  return validateEndpoint(d.url)?'':'请输入 HTTPS 服务根地址或本机 HTTP 地址。';
}
const modelBody=d=>({
  name:d.name.trim(),model:d.model.trim(),provider_id:d.providerId,capabilities:d.caps,
  max_output_tokens:d.output,timeout_s:d.timeout,reasoning:d.reasoning||null,
  reasoning_native:d.reasoning_native,deepseek_thinking:d.deepseek_thinking,note:d.note,
});
function saveModel(id){
  const draft=getModelDraft(id),error=modelBasicsValid(draft,id);
  if(error)return formError(error);
  if(!draft.caps.length)return formError('请至少选择一种模型能力。');
  if(draft.reasoning&&!/^[A-Za-z0-9_.-]{1,64}$/.test(draft.reasoning))return formError('推理强度请填写服务支持的等级标识。');
  const old=modelFor(id),body=modelBody(draft);
  if(old)body.expected_revision=draft.revision;
  saveAction(
    ()=>request(old?'/models/'+id:'/models',{method:old?'PATCH':'POST',body}),
    result=>{
      drafts.delete(draftKey('model',id));
      navigate(itemPath('models',result.id),{capture:false});
      toast(old?'模型配置已保存。':'模型已创建。');
    },
  );
}
function saveProvider(id,form){
  const d=getProviderDraft(id),error=providerValid(d,id);
  if(error)return formError(error);
  const old=providerFor(id),secret=form.querySelector('[name=apiKey]');
  const auth=old&&route.view==='auth';
  const body=auth?{api_key:secret.value.trim(),expected_revision:d.revision}
    :{type:d.type,name:d.name.trim(),provider:d.protocol,region:d.region,base_url:d.url.trim()};
  if(old&&!auth)body.expected_revision=d.revision;
  if(!old&&secret?.value.trim())body.api_key=secret.value.trim();
  if(auth&&!body.api_key)return formError('请输入要保存的 API Key。');
  if(secret)secret.value='';
  const path=auth?'/providers/'+id+'/credential':old?'/providers/'+id:'/providers';
  saveAction(()=>request(path,{method:auth?'PUT':old?'PATCH':'POST',body,credential:!!body.api_key}),
    result=>{
      drafts.delete(draftKey('provider',id));
      if(!old&&providerReturn){
        const target=providerReturn;
        providerReturn=null;
        const modelId=target.split('?')[0].split('/')[1];
        getModelDraft(modelId==='new'?undefined:modelId).providerId=result.id;
        navigate(target,{capture:false});
        toast('服务商已创建，模型草稿已保留。');
      }else{
        navigate(itemPath('providers',result.id||id),{capture:false});
        toast(auth?'凭据状态已更新。':'服务商已保存。');
      }
    });
}
function confirm(title,message,label,fn){
  confirmAction=fn;
  $('#model-api-confirm-title').textContent=title;
  $('#model-api-confirm-content').textContent=message;
  $('#model-api-confirm-button').textContent=label;
  $('#model-api-confirm-dialog').showModal();
}
async function runChecks(rows){
  const targets=rows.filter(m=>m?.enabled&&!checking.has(m.id));
  if(!targets.length)return toast('没有可以检查的已启用模型。');
  const origin=route.full;
  for(const m of targets)checking.add(m.id);
  renderPage();
  let successes=0,done=0;
  // Sequential requests keep provider quotas and workspace occupancy predictable.
  for(const m of targets){
    try{
      const result=await request('/models/'+m.id+'/checks',{method:'POST'});
      if(result.status==='ok')successes++;
      done++;
    }catch(error){toast(error.message);}
    finally{checking.delete(m.id);}
  }
  await loadCatalog({refresh:true});
  if(parseRoute()?.full===origin)renderPage();
  toast(`检查结束，${successes} 项通过，${done-successes} 项需复核，${targets.length-done} 项未完成。`);
}
function exportConfig(){
  const result={
    schema:'tieract-model-api-catalog-v1',
    exported_at:new Date().toISOString(),
    providers:data.providers.map(({id,type,name,protocol,region,url})=>({id,type,name,provider:protocol,region,base_url:url})),
    models:data.models.map(({id,enabled,...d})=>({id,enabled,...modelBody(d)})),
    default_model_id:data.defaultModel,roles:data.roles,
  };
  const address=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));
  const anchor=doc.createElement('a');
  anchor.href=address;
  anchor.download='tieract-model-api-config.json';
  anchor.click();
  setTimeout(()=>URL.revokeObjectURL(address),1000);
  toast('已导出目录配置。');
}
function manageModel(action,m){
  const id=m.id;
  if(action==='set-default'){
    saveAction(()=>request('/preferences',{method:'PUT',body:{default_model_id:id}}),()=>{
      renderPage();toast('已设为模型目录默认推荐。');
    });
  }else if(action==='clone'){
    drafts.set(draftKey('model'),{...structuredClone(m),name:m.name+' 副本'});
    navigate('models/new');
  }else if(action==='toggle-enabled'){
    const apply=()=>saveAction(()=>request('/models/'+id,{method:'PATCH',
      body:{expected_revision:m.revision,enabled:!m.enabled}}),()=>{
      drafts.delete(draftKey('model',id));renderPage();
      toast(m.enabled?'连接已停用。':'连接已启用，可以重新检查。');
    });
    if(m.enabled&&(rolesFor(id).length||data.defaultModel===id)){
      confirm('停用此模型？','停用会清除该模型的默认模型与角色绑定。','停用模型',apply);
    }else apply();
  }else if(action==='delete-model'){
    confirm('删除模型连接？',`将删除「${m.name}」的目录配置。引用此连接的配置需要重新选择模型后才能启动，历史证据可继续查看。`,'删除模型',
      ()=>saveAction(()=>request('/models/'+id+'?expected_revision='+m.revision,{method:'DELETE'}),()=>{
        drafts.delete(draftKey('model',id));selected.delete(id);
        navigate(listLocations.models,{capture:false});toast('模型连接已删除。');
      }));
  }
}
function credentialAction(action,p){
  const fromWorkbench=action==='bind-workbench';
  const apply=()=>saveAction(()=>request('/providers/'+p.id+'/credential'+(fromWorkbench?'/from-workbench':''),{
    method:'PUT',body:fromWorkbench?{expected_revision:p.revision}:{api_key:null,expected_revision:p.revision},
  }),()=>{
    drafts.delete(draftKey('provider',p.id));renderPage();
    toast(fromWorkbench?'已绑定当前工作台密钥。':'已清除服务商密钥。');
  });
  confirm(fromWorkbench?'复用工作台密钥？':'清除服务商密钥？',
    fromWorkbench?`确认在协议与服务地址一致时，为「${p.name}」绑定当前工作台密钥。`:
      `「${p.name}」关联模型需要重新认证和检查。`,
    fromWorkbench?'绑定工作台密钥':'清除密钥',apply);
}
function checkWizardTarget(target){
  if(target==='models/new/capabilities'){
    const error=modelBasicsValid(getModelDraft(),undefined);
    if(error){formError(error);return false;}
  }
  if(target==='providers/new/auth'){
    const error=providerValid(getProviderDraft(),undefined);
    if(error){formError(error);return false;}
  }
  return true;
}
root.addEventListener('click',event=>{
  const anchor=event.target.closest('a[href^="#/model-api/"]');
  if(anchor&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey&&event.button===0){
    const target=anchor.getAttribute('href').slice('#/model-api/'.length);
    event.preventDefault();
    if(target==='providers/new?from=model'){captureDraft();providerReturn=route.full;}
    if(target==='providers/new'&&!(route.section==='providers'&&route.id==='new'))providerReturn=null;
    if(!checkWizardTarget(target))return;
    if(anchor.hasAttribute('data-discard')){
      drafts.delete(anchor.dataset.discard);
      if(anchor.dataset.discard==='provider:new')providerReturn=null;
      navigate(target,{capture:false});
    }else navigate(target);
    return;
  }
  const node=event.target.closest('button[data-action]');
  if(!node||node.disabled)return;
  const {action,id}=node.dataset,m=modelFor(id),p=providerFor(id);
  if(action==='help')navigate('help');
  else if(action==='export')exportConfig();
  else if(action==='page')updateQuery({[node.dataset.scope||'page']:node.dataset.page});
  else if(action==='batch-check')runChecks(filteredModels());
  else if(action==='check-selected')runChecks(data.models.filter(m=>selected.has(m.id)));
  else if(action==='check-model')runChecks([m]);
  else if(action==='clear-selection'){selected.clear();renderPage();}
  else if(['set-default','clone','toggle-enabled','delete-model'].includes(action)&&m)manageModel(action,m);
  else if(['bind-workbench','clear-credential'].includes(action)&&p)credentialAction(action,p);
  else if(action==='discover-capabilities'&&m)saveAction(
    ()=>request('/models/'+m.id+'/capabilities',{method:'POST'}),()=>{
      renderPage();toast('已读取能力查询证据。');
    });
  else if(action==='reload-catalog'){
    loadError='';loaded=false;renderPage();
    loadCatalog({refresh:true}).then(renderPage);
  }else if(action==='reload-methods')loadMethodSources({force:true});
  else if(action==='reload-usage'){
    if(archiveLoading||usageState?.loading)return;
    archive=null;archiveError='';usageState=null;
    loadUsage();renderPage();
  }else if(action==='close-confirm'){
    $('#model-api-confirm-dialog').close();confirmAction=null;
  }else if(action==='confirm'){
    const callback=confirmAction;confirmAction=null;
    $('#model-api-confirm-dialog').close();callback?.();
  }
});
root.addEventListener('input',event=>{
  const el=event.target;
  if(el.id==='model-api-model-search'&&!event.isComposing){
    const value=el.value,cursor=el.selectionStart;
    updateQuery({q:value,page:''});
    const input=$('#model-api-model-search');input?.focus({preventScroll:true});
    try{input.setSelectionRange(cursor,cursor);}catch{}
  }else if(el.closest('#model-api-edit-form')&&el.name!=='apiKey')captureDraft();
});
root.addEventListener('change',event=>{
  const el=event.target;
  if(el.id==='model-api-provider-filter')updateQuery({provider:el.value,page:''});
  else if(el.id==='model-api-status-filter')updateQuery({status:el.value,page:''});
  else if(el.id==='model-api-log-filter')updateQuery({result:el.value,page:''});
  else if(el.id==='model-api-run-filter')updateQuery({run:el.value,call:'',page:''});
  else if(el.dataset.select){
    if(el.checked)selected.add(el.dataset.select);else selected.delete(el.dataset.select);
    renderPage();
  }else if(el.id==='model-api-select-all'){
    const models=filteredModels(),page=currentPage(models.length);
    for(const m of models.slice((page-1)*PAGE_SIZE,page*PAGE_SIZE)){
      if(el.checked)selected.add(m.id);else selected.delete(m.id);
    }
    renderPage();
  }else if(el.closest('#model-api-role-form'))$('#model-api-role-selection').innerHTML=roleSelection(modelFor(el.value));
  else if(el.closest('#model-api-edit-form')&&el.name!=='apiKey'){
    captureDraft();
    if(el.name==='providerId')$('#model-api-provider-endpoint').textContent=providerFor(el.value)?.url||'';
    if(el.name==='type'){
      const draft=getProviderDraft($('#model-api-edit-form').dataset.id||undefined),preset=providerPresets.find(p=>p.type===el.value);
      if(preset?.type==='custom')draft.type=preset.type;
      else if(preset)Object.assign(draft,preset);
      renderPage();
    }
    if(el.name==='connection_region'){
      const draft=getProviderDraft($('#model-api-edit-form').dataset.id||undefined);
      const region=providerPresets.find(p=>p.type===draft.type)?.regions.find(region=>region.id===el.value);
      if(region){draft.url=region.url;draft.region=region.label;renderPage();}
    }
  }
});
root.addEventListener('submit',event=>{
  const form=event.target;
  if(form.id==='model-api-edit-form'){
    event.preventDefault();
    if(!form.reportValidity())return;
    captureDraft();
    const id=form.dataset.id||undefined,action=form.dataset.submit;
    if(action==='next-model'||action==='next-provider'){
      const target=action==='next-model'?'models/new/capabilities':'providers/new/auth';
      if(checkWizardTarget(target))navigate(target);
    }else if(action==='save-model')saveModel(id);
    else if(action==='save-provider')saveProvider(id,form);
  }else if(form.id==='model-api-role-form'){
    event.preventDefault();
    const r=roleDefinitions.find(r=>r.id===form.dataset.role),id=new win.FormData(form).get('model');
    if(id&&!eligible(modelFor(id),r))return formError('该模型当前不可用于此角色，请重新选择。');
    saveAction(()=>request('/preferences',{method:'PUT',body:{roles:{[r.id]:id||null}}}),()=>{
      navigate('roles');toast(r.name+'的默认模型已保存。');
    });
  }else if(form.id==='model-api-adopt-form'){
    event.preventDefault();
    if(!form.reportValidity())return;
    const values=new win.FormData(form),{id,destination}=form.dataset,body={destination};
    if(destination==='router')body.weight=Number(values.get('weight'));
    if(destination==='method'){
      body.method_id=values.get('method_id');
      const name=values.get('name').trim();
      if(name)body.name=name;
    }
    const submit=()=>saveAction(()=>request('/models/'+id+'/adopt',{method:'POST',body}),result=>{
      adoptionResult=result;
      renderPage();toast('已采用所选目录连接。');
      if(destination==='method'){methodSources=null;loadMethodSources();}
      if((destination==='workbench'||destination==='router')&&result?.agent_config){
        doc.dispatchEvent(new win.CustomEvent('tieract:workbench-router-saved',{detail:result.agent_config}));
      }
    },{refresh:false});
    if(destination==='workbench')confirm('采用到工作台？','当前工作台的主模型连接与推理参数将更新。','应用到工作台',submit);
    else submit();
  }
});
$('#model-api-confirm-dialog').addEventListener('close',()=>{confirmAction=null;});
doc.addEventListener('tieract:model-api-route',async event=>{
  const target=parseRoute();
  if(!target)return;
  renderPage();
  if(!loaded){
    await loadCatalog();
    if(parseRoute()?.full!==target.full)return;
    renderPage();
  }
  if(target.view==='adopt'&&target.params.get('destination')==='method'&&!methodLoadError)loadMethodSources();
  if(isUsageRoute(target))loadUsage();
  if(event.detail?.focus!==false&&target.path!==lastFocusPath)$('#model-api-page-title').focus({preventScroll:true});
  lastFocusPath=target.path;
});
let lastFocusPath;
}
