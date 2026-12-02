import {catalogModelLink,managedCatalogRef} from './catalog_model_picker.js';
import {capabilities,catalogFetch} from './model_api_data.js';
import {workspaceFetch} from './connection_state.js';

const MAX_TARGETS=16;
const strategies={
  weighted:{label:'加权随机',caption:'每次请求按权重抽样。',glyph:'⇄'},
  decision_model:{label:'决策模型',caption:'由指定模型为每次生成请求挑选目标。',glyph:'◇'},
  priority:{label:'固定优先',caption:'每次请求选中首个已启用的目标。',glyph:'→'},
};
const strategyKeys=Object.keys(strategies);
const harnessNames={
  workbench:'工作台视觉闭环',uni_robot_agent:'uni-robot-agent',qwen_code:'Qwen Code',
  codex_cli:'Codex CLI',claude_code:'Claude Code',dsh:'DeepSeek Harness',
};

export function routingDraft(router) {
  const {enabled=false,seed=null,strategy='weighted',decision_target_id=null,
    decision_fallback='weighted',targets=[]}=router??{};
  return {enabled,seed,strategy,decision_target_id,decision_fallback,targets:targets.map(
    ({has_api_key,api_key,...target})=>structuredClone(target),
  )};
}

export function eligibleDecisionTargets(targets) {
  return targets.filter(target=>target.weight>0&&target.provider==='compatible'&&managedCatalogRef(target.catalog_ref));
}

function catalogEntryTarget({model,provider,reference},id) {
  return {
    id,catalog_ref:reference,provider:provider.provider,model:model.model,base_url:provider.base_url,
    reasoning:model.reasoning??null,deepseek_thinking:model.deepseek_thinking??'enabled',
    max_output_tokens:model.max_output_tokens??16384,timeout_s:model.timeout_s??120,weight:1,price:null,
  };
}

async function requestWorkbench(path, payload, fetcher) {
  const response=await fetcher('/api/agent/'+path,{
    signal:AbortSignal.timeout(15000),
    ...(payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{cache:'no-store'}),
  });
  const data=await response.json().catch(()=>null);
  if(response.ok&&data&&Object.hasOwn(data,'router'))return data;
  const detail=data?.detail;
  const message=typeof detail==='string'?detail:Array.isArray(detail)
    ?detail.slice(0,3).map(item=>item.msg).join('；')
    :data?.message||'工作台路由配置读取或保存失败。';
  const error=new Error(message);
  error.status=response.status;
  throw error;
}

function modelAvailability(model) {
  if(!model)return ['waiting','目录项未找到'];
  if(!model.enabled)return ['waiting','目录已停用'];
  if(model.check?.stale)return ['waiting','需要重新检查'];
  if(model.check?.inference_verified===true)return ['ready','已验证'];
  if(model.check?.status==='error')return ['error','连接异常'];
  return ['waiting','待检查'];
}

function routeWarnings({enabled,strategy,decision_target_id,targets,seed}, supported) {
  if(!supported.length)return '当前工作区的后端尚未提供模型路由表保存。';
  if(!supported.includes(strategy))return '当前工作台执行框架不支持所选策略。';
  if(seed!==null&&(!Number.isSafeInteger(seed)||seed<0))return '随机种子需为 0 到 9007199254740991 之间的整数。';
  const weights=targets.map(target=>target.weight);
  if(weights.some(weight=>!Number.isFinite(weight)||weight<0)||!Number.isFinite(weights.reduce((sum,weight)=>sum+weight,0))) {
    return '目标权重须为非负有限数值。';
  }
  if(enabled&&!weights.some(weight=>weight>0))return '请至少启用一个正权重模型。';
  if(enabled&&strategy==='decision_model'&&!eligibleDecisionTargets(targets).some(target=>target.id===decision_target_id)) {
    return '请选择已启用、由模型 API 托管且支持 Chat Completions 的决策模型。';
  }
  return '';
}

export function installModelRoutingTable(host,{request=catalogFetch,fetcher=workspaceFetch}={}) {
  const doc=host.ownerDocument;
  const make=(tag,value,cls)=>{
    const element=doc.createElement(tag);
    if(value!==undefined)element.textContent=value;
    if(cls)element.className=cls;
    return element;
  };
  const button=(value,callback,label)=>{
    const control=make('button',value,'model-route-button');
    control.type='button';
    control.addEventListener('click',callback);
    if(label)control.setAttribute('aria-label',label);
    return control;
  };
  const labelFor=(input,text)=>{
    const label=make('label',undefined,'model-route-field');
    label.append(make('span',text),input);
    return label;
  };
  host.innerHTML='<div class="model-route-page">'
    +'<header class="model-route-head"><div><h1>模型路由表</h1><p>配置仿真工作台的模型请求如何分配。</p></div><div class="model-route-actions"><a href="#/model-api/models">管理模型 API ↗</a><a href="#/lab/capture">配置测评方法 ↗</a></div></header>'
    +'<div class="model-route-scope"><div><strong>当前仿真工作台</strong><span data-router-state></span></div><button class="model-route-button" type="button" data-refresh>重新读取</button></div>'
    +'<p class="model-route-notice" data-status role="status" aria-live="polite"></p>'
    +'<fieldset class="model-route-edit" aria-label="工作台模型路由配置" hidden disabled>'
    +'<section class="model-route-panel"><div class="model-route-panel-head"><h2>请求策略</h2><label class="model-route-switch"><input type="checkbox" data-enabled>启用模型路由</label></div><div class="model-route-strategies" role="radiogroup" aria-label="模型路由策略"></div><div class="model-route-decision" data-decision hidden></div></section>'
    +'<section class="model-route-panel model-route-target-panel"><div class="model-route-panel-head"><div><h2>路由目标</h2><p class="model-route-row-summary" data-summary></p></div><div class="model-route-actions"><button class="model-route-button" type="button" data-add aria-expanded="false">＋ 添加目录模型</button></div></div>'
    +'<div data-picker class="model-route-picker" hidden></div>'
    +'<p data-empty class="model-route-empty" hidden>暂无路由目标，可从模型 API 目录添加。</p><div class="model-route-scroll" data-table-scroll><table class="model-route-table"><thead><tr><th scope="col">模型 / 服务商</th><th scope="col">连接 / 能力</th><th scope="col">参与路由</th><th scope="col" data-share>权重</th><th scope="col">适用说明</th><th scope="col" class="model-route-row-actions">操作</th></tr></thead><tbody></tbody></table></div>'
    +'<div class="model-route-panel-foot"><details data-seed-section><summary>抽样设置</summary><p>留空时由系统生成并记录种子。</p></details><p data-catalog-status class="model-route-catalog-note"></p></div></section>'
    +'<div class="model-route-footer"><div><p data-save-state></p><p data-validation></p></div><div class="model-route-actions"><button type="button" class="model-route-button" data-reset>撤销修改</button><button type="button" class="model-route-button model-route-primary" data-save>应用到工作台</button></div></div>'
    +'</fieldset></div>';
  const $=selector=>host.querySelector(selector);
  const edit=$('.model-route-edit'),tbody=$('tbody');
  const status=$('[data-status]'),catalogStatus=$('[data-catalog-status]');
  const add=$('[data-add]'),picker=$('[data-picker]'),toggle=$('[data-enabled]');
  const refresh=$('[data-refresh]'),reset=$('[data-reset]'),save=$('[data-save]');
  const strategyOptions=new Map(),priorWeights=new Map();
  let baseline=null,draft=routingDraft(null),agent=null,catalog=new Map(),supported=[];
  let configLoaded=false,catalogLoaded=false,working=false,generation=0,conflict=false;

  for(const key of strategyKeys){
    const {label,caption,glyph}=strategies[key];
    const option=make('label',undefined,'model-route-strategy');
    const icon=make('span',glyph,'model-route-strategy-icon');
    icon.setAttribute('aria-hidden','true');
    const radio=make('input');
    radio.type='radio';
    radio.name='model-route-strategy';
    radio.value=key;
    const labels=make('span',undefined,'model-route-strategy-copy');
    labels.append(make('strong',label),make('small',caption));
    option.append(radio,icon,labels);
    $('.model-route-strategies').append(option);
    strategyOptions.set(key,{option,radio});
    radio.onchange=()=>{
      if(!radio.checked)return;
      draft.strategy=key;
      setNotice();
      renderRows();
      update();
    };
  }
  const decision=make('select'),fallback=make('select');
  const emptyDecision=make('option','选择决策模型');
  emptyDecision.value='';
  for(const key of ['weighted','priority']){
    const option=make('option',strategies[key].label);
    option.value=key;
    fallback.append(option);
  }
  $('[data-decision]').append(labelFor(decision,'决策模型'),labelFor(fallback,'回退策略'),
    make('p','从已启用的 Chat Completions 目录目标选择决策模型。辅助请求也使用回退策略，决策调用单独计量。','model-route-decision-help'));
  decision.onchange=()=>{draft.decision_target_id=decision.value||null;update();};
  fallback.onchange=()=>{draft.decision_fallback=fallback.value;renderRows();update();};

  const seed=make('input');
  seed.type='number';
  seed.min='0';
  seed.max='9007199254740991';
  seed.step='1';
  seed.placeholder='自动生成';
  $('[data-seed-section]').append(labelFor(seed,'Router 随机种子'));
  seed.oninput=()=>{draft.seed=seed.value===''?null:Number(seed.value);update();};

  const catalogSelect=make('select');
  const addSelected=button('加入路由表',()=>{
    const item=catalog.get(catalogSelect.value);
    if(!item?.reference||draft.targets.length>=MAX_TARGETS||draft.targets.some(target=>managedCatalogRef(target.catalog_ref)?.model_id===item.model.id))return;
    const ids=new Set(draft.targets.map(target=>target.id));
    const id=ids.has(item.model.id)?'model_'+crypto.randomUUID().slice(0,12):item.model.id;
    draft.targets.push(catalogEntryTarget(item,id));
    setPicker(false);
    renderRows();
    update();
    tbody.lastElementChild?.querySelector('input')?.focus();
  });
  catalogSelect.onchange=()=>{addSelected.disabled=!catalogSelect.value;};
  picker.append(labelFor(catalogSelect,'模型 API 目录'),addSelected,
    button('取消',()=>{setPicker(false);add.focus();}));
  function setPicker(open) {
    picker.hidden=!open;
    add.setAttribute('aria-expanded',String(open));
    if(open){
      renderPicker();
      catalogSelect.focus();
    }
  }
  function renderPicker() {
    const value=catalogSelect.value;
    const used=new Set(draft.targets.map(target=>managedCatalogRef(target.catalog_ref)?.model_id));
    const options=[make('option','选择已配置的模型')];
    options[0].value='';
    for(const {model,provider,reference} of catalog.values()){
      if(!model.enabled||!reference||used.has(model.id)||!['compatible','openai','anthropic'].includes(provider?.provider))continue;
      const option=make('option',[model.name,model.model,provider.name].filter(Boolean).join(' · '));
      option.value=model.id;
      options.push(option);
    }
    if(options.length===1)options[0].textContent='暂无可添加的目录模型';
    catalogSelect.replaceChildren(...options);
    catalogSelect.value=options.some(option=>option.value===value)?value:'';
    catalogSelect.disabled=options.length===1;
    addSelected.disabled=!catalogSelect.value;
  }
  add.onclick=()=>setPicker(picker.hidden);
  toggle.onchange=()=>{draft.enabled=toggle.checked;setNotice();update();};

  function entryFor(target) {
    const reference=managedCatalogRef(target.catalog_ref);
    return reference?catalog.get(reference.model_id):null;
  }
  function displayName(target) {
    return entryFor(target)?.model.name||target.model;
  }
  function renderDecision() {
    const value=draft.decision_target_id;
    const possible=eligibleDecisionTargets(draft.targets);
    const options=possible.map(target=>{
      const option=make('option',displayName(target));
      option.value=target.id;
      return option;
    });
    if(value&&!possible.some(target=>target.id===value)){
      const unavailable=make('option','原决策模型不可用，请改选');
      unavailable.value=value;
      unavailable.disabled=true;
      options.push(unavailable);
    }
    decision.replaceChildren(emptyDecision,...options);
    decision.value=value??'';
    fallback.value=draft.decision_fallback;
    $('[data-decision]').hidden=draft.strategy!=='decision_model';
  }
  function hasPriority() {
    return draft.strategy==='priority'||draft.strategy==='decision_model'&&draft.decision_fallback==='priority';
  }
  function renderShare() {
    const total=draft.targets.reduce((sum,target)=>sum+target.weight,0);
    let order=0;
    for(const [index,row] of [...tbody.children].entries()){
      const target=draft.targets[index];
      const display=row.querySelector('[data-allocation]');
      const decisionRole=draft.strategy==='decision_model'&&target.id===draft.decision_target_id?' · 决策模型':'';
      const ranked=target.weight>0?++order:0;
      const allocation=hasPriority()?(ranked?'第 '+ranked+' 优先':'未参与')
        :Number.isFinite(total)&&total>0?(100*(target.weight/total)).toFixed(1)+'%':'—';
      display.textContent=allocation+decisionRole;
      row.toggleAttribute('data-muted-row',!(target.weight>0));
    }
  }
  function renderRows() {
    const priority=hasPriority();
    $('[data-share]').textContent=priority?'优先顺序':draft.strategy==='decision_model'?'回退权重':'权重 / 预计概率';
    const fragment=doc.createDocumentFragment();
    for(const [index,target] of draft.targets.entries()){
      const row=make('tr'),name=displayName(target),ref=managedCatalogRef(target.catalog_ref),entry=entryFor(target);
      const modelCell=make('th');
      modelCell.scope='row';
      if(ref){
        const link=make('a',name,'model-route-model-link');
        link.href=catalogModelLink(ref.model_id,'check');
        modelCell.append(link);
      }else modelCell.append(make('span',name,'model-route-model-link'));
      const modelProvider=entry?.provider?.name||(!ref?'旧版直连':target.provider);
      modelCell.append(make('small',name===target.model?modelProvider:target.model+' · '+modelProvider,'model-route-meta'));
      const statusCell=make('td');
      const [tone,text]=ref?modelAvailability(entry?.model):['waiting','旧版连接'];
      const badge=make('span',text,'model-route-badge');
      badge.dataset.tone=tone;
      statusCell.append(badge);
      if(entry?.model.capabilities?.length){
        const known=entry.model.capabilities.map(key=>capabilities[key]).filter(Boolean);
        if(known.length)statusCell.append(make('small',known.join(' · '),'model-route-meta'));
      }

      const activeCell=make('td');
      const active=make('input');
      active.type='checkbox';
      active.checked=target.weight>0;
      active.setAttribute('aria-label','启用 '+name+' 参与路由');
      activeCell.append(active);

      const shareCell=make('td');
      const share=make('div',undefined,'model-route-share');
      const allocation=make('span');
      allocation.dataset.allocation='';
      const weight=make('input');
      weight.type='number';
      weight.min='0';
      weight.step='any';
      weight.value=String(target.weight);
      weight.setAttribute('aria-label',name+' 的权重');
      weight.hidden=priority;
      weight.oninput=()=>{
        target.weight=weight.value===''?NaN:Number(weight.value);
        active.checked=target.weight>0;
        if(active.checked)priorWeights.set(target.id,target.weight);
        update();
      };
      active.onchange=()=>{
        if(target.weight>0)priorWeights.set(target.id,target.weight);
        target.weight=active.checked?priorWeights.get(target.id)||1:0;
        weight.value=String(target.weight);
        update();
      };
      share.append(weight,allocation);
      shareCell.append(share);

      const noteCell=make('td'),note=make('input');
      note.type='text';
      note.maxLength=280;
      note.placeholder='可选';
      note.value=target.note??'';
      note.setAttribute('aria-label',name+' 的适用说明');
      note.oninput=()=>{target.note=note.value;update();};
      noteCell.append(note);

      const actions=make('td',undefined,'model-route-row-actions');
      const cellActions=make('div');
      if(priority){
        const move=(next)=>{
          [draft.targets[index],draft.targets[next]]=[draft.targets[next],draft.targets[index]];
          renderRows();
          update();
          tbody.children[next]?.querySelector('[data-move]')?.focus();
        };
        const up=button('↑',()=>move(index-1),'上移 '+name);
        const down=button('↓',()=>move(index+1),'下移 '+name);
        up.title=up.getAttribute('aria-label');
        down.title=down.getAttribute('aria-label');
        up.dataset.move=down.dataset.move='';
        up.disabled=index===0;
        down.disabled=index===draft.targets.length-1;
        cellActions.append(up,down);
      }
      cellActions.append(button('移除',()=>{
        draft.targets.splice(index,1);
        priorWeights.delete(target.id);
        if(draft.decision_target_id===target.id)draft.decision_target_id=null;
        renderRows();
        update();
        (tbody.children[Math.min(index,tbody.children.length-1)]?.querySelector('input')||add).focus();
      },'移除 '+name));
      actions.append(cellActions);
      row.append(modelCell,statusCell,activeCell,shareCell,noteCell,actions);
      fragment.append(row);
    }
    tbody.replaceChildren(fragment);
    $('[data-empty]').hidden=!!draft.targets.length;
    $('[data-table-scroll]').hidden=!draft.targets.length;
    if(!picker.hidden)renderPicker();
    renderShare();
  }
  function setNotice(message='',tone='neutral'){
    status.textContent=message;
    status.dataset.tone=tone;
    status.hidden=!message;
  }
  function dirty() {
    return JSON.stringify(draft)!==JSON.stringify(routingDraft(baseline));
  }
  function update() {
    const selected=draft.strategy;
    for(const [key,{option,radio}] of strategyOptions){
      radio.checked=key===selected;
      radio.disabled=!supported.includes(key);
      option.toggleAttribute('data-selected',key===selected);
      option.toggleAttribute('data-available',supported.includes(key));
    }
    toggle.checked=draft.enabled;
    edit.hidden=!configLoaded;
    edit.disabled=working;
    refresh.disabled=working;
    refresh.textContent=dirty()?'放弃修改并重新读取':'重新读取';
    const ready=draft.targets.filter(target=>target.weight>0).length;
    $('[data-summary]').textContent=ready+' 个已启用 · '+draft.targets.length+' 个目标';
    $('[data-router-state]').textContent=agent?(harnessNames[agent.harness]||agent.harness||'未选择执行框架')
      +' · '+(baseline?.enabled?'已启用 '+(strategies[baseline.strategy||'weighted']?.label||'模型路由'):'路由未启用'):'';
    add.disabled=!catalogLoaded||draft.targets.length>=MAX_TARGETS;
    $('[data-seed-section]').hidden=hasPriority();
    $('[data-save-state]').textContent=working?'正在处理…':dirty()?'有未应用的修改':'已同步到当前工作台';
    const warning=configLoaded?routeWarnings(draft,supported):'';
    $('[data-validation]').textContent=warning;
    save.disabled=working||conflict||!dirty()||Boolean(warning);
    reset.disabled=working||!dirty();
    renderDecision();
    renderShare();
  }
  function acceptConfig(config){
    agent=config;
    baseline=structuredClone(config.router??null);
    supported=Array.isArray(config.model_router_strategies)?config.model_router_strategies.filter(key=>strategyKeys.includes(key)):[];
    draft=routingDraft(baseline);
    configLoaded=true;
    conflict=false;
    priorWeights.clear();
    seed.value=draft.seed??'';
    setPicker(false);
    renderRows();
  }
  async function load() {
    if(working)return;
    working=true;
    const ticket=++generation;
    setNotice('正在读取工作台配置和模型目录…');
    update();
    const [config,models]=await Promise.allSettled([
      requestWorkbench('config',null,fetcher),
      request('/catalog'),
    ]);
    if(ticket!==generation)return;
    working=false;
    if(models.status==='fulfilled'){
      const providers=new Map(models.value.providers.map(provider=>[provider.id,provider]));
      catalog=new Map(models.value.models.map(model=>[model.id,{
        model,provider:providers.get(model.provider_id),reference:managedCatalogRef(model.connection_ref),
      }]));
      catalogLoaded=true;
      catalogStatus.textContent='连接状态来自模型 API 最近一次检查。';
    }else{
      catalogLoaded=false;
      catalogStatus.textContent='暂未读取到模型 API 目录。可重新读取以刷新连接状态。';
    }
    if(config.status==='fulfilled'){
      acceptConfig(config.value);
      setNotice();
    }else{
      setNotice(config.reason?.message||'工作台路由配置读取失败。','error');
    }
    update();
  }
  async function persist() {
    if(save.disabled)return;
    working=true;
    update();
    setNotice('正在应用模型路由…');
    try{
      const config=await requestWorkbench('router',{router:draft,expected:baseline},fetcher);
      acceptConfig(config);
      doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:workbench-router-saved',{detail:config}));
      setNotice('模型路由已应用到当前工作台。','success');
    }catch(error){
      if(error.status===409)conflict=true;
      if(error.name==='TimeoutError')conflict=true;
      setNotice(error.name==='TimeoutError'?'保存回执超时。请重新读取工作台配置确认结果。':
        error.status===409?(error.message+' 请重新读取后核对。'):error.message,'error');
    }finally{
      working=false;
      update();
    }
  }
  refresh.onclick=()=>void load();
  reset.onclick=()=>{
    acceptConfig(agent);
    setNotice();
    update();
  };
  save.onclick=()=>void persist();
  return {open:()=>{if(!configLoaded||!dirty())void load();}};
}
