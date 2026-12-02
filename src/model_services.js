// Official public API endpoints, checked against the linked documentation on 2026-11-14.
// These are connection presets, not claims about model availability or account access.
export const MODEL_SERVICES = [
  {id:'deepseek',label:'DeepSeek',provider:'compatible',url:'https://api.deepseek.com',aliases:['https://api.deepseek.com/v1'],docs:'https://api-docs.deepseek.com/'},
  {id:'qwen',label:'阿里云百炼 · 千问',provider:'compatible',docs:'https://help.aliyun.com/zh/model-studio/base-url',regions:[
    {id:'beijing',label:'北京',url:'https://dashscope.aliyuncs.com/compatible-mode/v1'},
    {id:'singapore',label:'新加坡',url:'https://dashscope-intl.aliyuncs.com/compatible-mode/v1'},
    {id:'virginia',label:'美国（弗吉尼亚）',url:'https://dashscope-us.aliyuncs.com/compatible-mode/v1'},
    {id:'hongkong',label:'中国香港',url:'https://cn-hongkong.dashscope.aliyuncs.com/compatible-mode/v1'}
  ]},
  {id:'kimi',label:'Kimi · 月之暗面',provider:'compatible',url:'https://api.moonshot.cn/v1',docs:'https://platform.kimi.com/docs/get-api-key'},
  {id:'zhipu',label:'智谱 · GLM',provider:'compatible',url:'https://open.bigmodel.cn/api/paas/v4',docs:'https://docs.bigmodel.cn/cn/guide/develop/openai/introduction'},
  {id:'siliconflow',label:'硅基流动',provider:'compatible',url:'https://api.siliconflow.cn/v1',docs:'https://docs.siliconflow.cn/docs/userguide/quickstart'},
  {id:'openai',label:'OpenAI',provider:'openai',url:'https://api.openai.com/v1',docs:'https://developers.openai.com/api/reference/resources/responses/methods/create'},
  {id:'anthropic',label:'Anthropic · Claude',provider:'anthropic',url:'https://api.anthropic.com',docs:'https://platform.claude.com/docs/en/api/overview'}
];

const normalize = value => String(value||'').trim().replace(/\/+$/,'');
export function identifyModelService(provider,baseUrl){
  if(provider==='codex')return {id:'codex'};
  if(provider==='custom')return {id:'managed'};
  if(!provider)return {id:''};
  const url=normalize(baseUrl);
  for(const service of MODEL_SERVICES){
    if(service.provider!==provider)continue;
    for(const region of service.regions||[{url:service.url}]){
      if([region.url,...(service.aliases||[])].some(address=>normalize(address)===url))return {id:service.id,region:region.id};
    }
  }
  return {id:url?'custom':''};
}

// Uses the original form controls and their existing change handlers. Nothing is
// saved, validated remotely, or inferred from the model name by this component.
export function createModelServicePicker({provider,url,key,model,mount,allowManaged=false,allowLogin=false,urlEvent='input'}){
  const doc=mount.ownerDocument,view=doc.defaultView;
  const providerLabel=provider.closest('label'),urlLabel=url.closest('label');
  const root=doc.createElement('div');root.className='model-service-picker';
  root.innerHTML='<div class="model-service-fields"><label>模型服务<select data-service="name" aria-label="模型服务"></select></label><label data-service="region-field" hidden>服务地域<select data-service="region" aria-label="服务地域"></select></label></div><p class="model-service-hint" data-service="hint"></p><details class="model-service-info" data-service="info"><summary>查看连接信息</summary><div><code data-service="address"></code><a data-service="docs" target="_blank" rel="noopener noreferrer">官方接入文档 ↗</a><button type="button" data-service="custom">使用自定义地址</button></div></details>';
  mount.prepend(root);
  const query=name=>root.querySelector(`[data-service="${name}"]`);
  const select=query('name'),regionSelect=query('region'),hint=query('hint'),info=query('info');
  select.required=!!provider.required;
  const option=(value,label,parent=select)=>{const el=doc.createElement('option');el.value=value;el.textContent=label;parent.append(el);return el;};
  option('','选择模型服务').disabled=true;
  for(const service of MODEL_SERVICES)option(service.id,service.label);
  if(allowLogin)option('codex','Codex 登录');
  if(allowManaged)option('managed','由外部执行服务管理');
  option('custom','自定义 / 代理 / 私有部署');
  let state={id:''},applying=false,customSelected=false,allowedProviders=null;
  const providerAllowed=protocol=>!allowedProviders||allowedProviders.includes(protocol);
  const identify=()=>{const value=identifyModelService(provider.value,url.value);return value.id==='managed'&&!allowManaged?{id:'custom'}:value;};
  const setHidden=(node,hidden)=>{if(node.hidden!==hidden)node.hidden=hidden;};
  const emit=(element,type)=>element.dispatchEvent(new view.Event(type,{bubbles:true}));

  function render(){
    const service=MODEL_SERVICES.find(item=>item.id===state.id);
    const managed=['codex','managed'].includes(state.id),custom=state.id==='custom';
    select.value=state.id;
    select.disabled=provider.disabled;regionSelect.disabled=provider.disabled;
    setHidden(providerLabel,!custom);setHidden(urlLabel,!custom);url.readOnly=!custom;
    setHidden(query('region-field'),!service?.regions);
    regionSelect.replaceChildren();
    for(const region of service?.regions||[])option(region.id,region.label,regionSelect);
    if(state.region)regionSelect.value=state.region;
    const text=service?(service.regions?'地址已自动配置，请选择与密钥对应的地域。':'官方地址已自动配置，无需手动填写。'):managed?(state.id==='codex'?'使用当前工作区的 Codex 登录，无需填写地址和密钥。':'模型连接由外部执行服务管理。'):custom?'适用于代理、专属域名或本地部署，沿用你的连接参数。':'选择服务后自动配置连接地址与协议。';
    if(hint.textContent!==text)hint.textContent=text;
    setHidden(info,!service);
    if(service){query('address').textContent=url.value;query('docs').href=service.docs;}
  }
  function sync({reset=false}={}){
    if(applying)return;
    if(reset)customSelected=false;
    state=customSelected?{id:'custom'}:identify();
    render();
  }
  function choose(id,regionId){
    if(provider.disabled)return;
    if(id==='custom'){
      // The custom escape hatch exposes existing values without rewriting them.
      customSelected=true;state={id:'custom'};render();return;
    }
    const service=MODEL_SERVICES.find(item=>item.id===id);
    if(!service&&!['codex','managed'].includes(id))return;
    const old=identify();
    const region=service?.regions?.find(item=>item.id===regionId)||service?.regions?.[0];
    const nextProvider=service?.provider||(id==='codex'?'codex':'custom');
    if(!providerAllowed(nextProvider))return;
    const sameService=old.id===id;
    // Preserve accepted aliases verbatim when reselecting the same endpoint:
    // saved credentials are bound to the exact provider/address by the backend.
    const nextUrl=sameService&&old.region===region?.id?url.value:region?.url||service?.url||url.value||'https://api.openai.com/v1';
    const providerChanged=provider.value!==nextProvider,changed=providerChanged||url.value!==nextUrl;
    if(!changed){customSelected=false;state={id,region:region?.id};render();return;}
    applying=true;customSelected=false;
    try{
      if(changed&&key){key.value='';key.placeholder='输入此服务的 API Key';}
      if(changed&&!sameService)model.value='';
      provider.value=nextProvider;url.value=nextUrl;
      // Old handlers may supply protocol defaults; give them the final endpoint
      // before triggering them and restore only this explicitly chosen endpoint.
      if(providerChanged)emit(provider,'change');url.value=nextUrl;
      state={id,region:region?.id};emit(url,urlEvent);render();
    }finally{applying=false;}
  }
  select.addEventListener('change',()=>choose(select.value));
  regionSelect.addEventListener('change',()=>choose(state.id,regionSelect.value));
  query('custom').addEventListener('click',()=>choose('custom'));
  provider.addEventListener('change',()=>sync());url.addEventListener(urlEvent,()=>sync());
  const observer=new view.MutationObserver(()=>{select.disabled=provider.disabled;regionSelect.disabled=provider.disabled;});
  observer.observe(provider,{attributes:true,attributeFilter:['disabled']});
  sync();
  return {root,sync,selectService:choose,destroy:()=>observer.disconnect(),setAllowedProviders(providers){
    if(allowedProviders===providers)return;
    allowedProviders=providers;
    for(const service of MODEL_SERVICES)select.querySelector(`option[value="${service.id}"]`).disabled=!providerAllowed(service.provider);
  }};
}
