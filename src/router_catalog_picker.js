import {catalogFetch} from './model_api_data.js';
import {managedCatalogRef} from './catalog_model_picker.js';

export function installRouterCatalogPicker(toolbar, targetIds, addTarget, request = catalogFetch) {
  const doc=toolbar.ownerDocument;
  const open=doc.createElement('button');
  open.type='button';
  open.className='secondary';
  open.textContent='从模型 API 添加';
  open.setAttribute('aria-expanded','false');
  toolbar.prepend(open);

  const panel=doc.createElement('fieldset');
  panel.className='router-target router-directory-panel';
  panel.hidden=true;
  panel.innerHTML=`<legend>从模型 API 选择路由目标</legend><div class="config-columns">
    <label>目录模型<select aria-label="Router 目录模型"></select></label>
    <label>目标权重<input type="number" aria-label="目录目标权重" min="0.0001" max="100000" step="any" value="1"></label>
    </div><p role="status" class="config-help"></p><div class="router-buttons">
    <a href="#/model-api/models" target="_blank" rel="noopener">管理模型 API ↗</a>
    <button type="button" class="primary" data-confirm>加入当前配置</button>
    <button type="button" class="secondary" data-close>取消</button></div>`;
  toolbar.after(panel);

  const select=panel.querySelector('select');
  const weight=panel.querySelector('input');
  const notice=panel.querySelector('[role=status]');
  const confirm=panel.querySelector('[data-confirm]');
  select.disabled=weight.disabled=confirm.disabled=true;
  let generation=0,choices=new Map();
  function hide(restoreFocus=true){
    generation++;
    panel.hidden=true;
    select.disabled=weight.disabled=confirm.disabled=true;
    open.setAttribute('aria-expanded','false');
    if(restoreFocus)open.focus();
  }
  open.onclick=async()=>{
    if(!panel.hidden){hide();return;}
    const ticket=++generation;
    panel.hidden=false;
    weight.disabled=false;
    open.setAttribute('aria-expanded','true');
    confirm.disabled=select.disabled=true;
    select.replaceChildren();
    weight.value='1';
    notice.textContent='正在读取模型 API…';
    try{
      const catalog=await request('/catalog');
      if(ticket!==generation)return;
      const providers=new Map(catalog.providers.map(row=>[row.id,row]));
      const existing=new Set(targetIds());
      choices=new Map();
      for(const model of catalog.models){
        const provider=providers.get(model.provider_id);
        const reference=managedCatalogRef(model.connection_ref);
        if(!model.enabled||!provider||!reference||existing.has(model.id)
            ||!['compatible','openai','anthropic'].includes(provider.provider))continue;
        choices.set(model.id,{model,provider,reference});
        const option=doc.createElement('option');
        option.value=model.id;
        option.textContent=[model.name,model.model,provider.name].filter(Boolean).join(' · ');
        select.append(option);
      }
      confirm.disabled=select.disabled=!choices.size||existing.size>=16;
      notice.textContent=existing.size>=16?'Router 已有 16 个目标。':!choices.size?'暂无可添加的目录模型。':'应用当前配置后生效。';
      if(!select.disabled)select.focus();
    }catch(error){
      if(ticket===generation)notice.textContent=error.message;
    }
  };
  panel.querySelector('[data-close]').onclick=()=>hide();
  confirm.onclick=()=>{
    const entry=choices.get(select.value),amount=Number(weight.value),existing=targetIds();
    if(!entry||existing.includes(select.value)||existing.length>=16){
      notice.textContent='此目标已加入，或 Router 已达到 16 个目标。';return;
    }
    if(!Number.isFinite(amount)||amount<=0||amount>100000){
      notice.textContent='请输入大于 0、至多 100000 的权重。';weight.focus();return;
    }
    const {model,provider,reference}=entry;
    addTarget({
      id:model.id,provider:provider.provider,model:model.model,base_url:provider.base_url,catalog_ref:reference,
      reasoning:model.reasoning??null,deepseek_thinking:model.deepseek_thinking??'enabled',
      max_output_tokens:model.max_output_tokens??16384,timeout_s:model.timeout_s??120,weight:amount,
    });
    hide();
  };
  return {close:()=>hide(false)};
}
