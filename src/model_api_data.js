import {workspaceFetch} from './connection_state.js';
import {MODEL_SERVICES} from './model_services.js';

export const protocols = {compatible:'Chat Completions', openai:'Responses API', anthropic:'Messages API', codex:'Codex 登录'};
export const capabilities = {text:'文本', vision:'视觉', tools:'工具调用', reasoning:'推理'};
const colors = {qwen:'violet', deepseek:'blue', anthropic:'sand', custom:'teal'};
export const providerPresets = [
  ...MODEL_SERVICES.map(service=>{
    const region=service.regions?.[0];
    return {type:service.id, name:service.label, protocol:service.provider,
      region:region?.label||'', url:service.url||region?.url||'', regions:service.regions||[]};
  }),
  {type:'codex', name:'Codex 登录', protocol:'codex', region:'', url:'https://api.openai.com/v1', regions:[]},
  {type:'custom', name:'自定义服务', protocol:'compatible', region:'', url:'', regions:[]},
];

export const roleDefinitions = [
  {id:'planner',name:'任务规划',en:'Planner',icon:'route',description:'选择适用于任务规划的目录偏好。',required:['text','tools']},
  {id:'actor',name:'动作执行',en:'Actor',icon:'bot',description:'选择适用于视觉和工具调用的目录偏好。',required:['vision','tools']},
  {id:'router',name:'模型路由',en:'Router',icon:'branches',description:'选择一个优先推荐的目录连接。',required:['text']},
  {id:'verifier',name:'结果验证',en:'Verifier',icon:'shield',description:'选择适用于视觉核验的目录偏好。',required:['vision']},
];

export const blankCatalog = ()=>({providers:[], models:[], defaultModel:null, roles:{}, logs:[]});
export const formatTime = value=>{
  const time=new Date(value);
  return value&&Number.isFinite(time.getTime())
    ? new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',dateStyle:'short',timeStyle:'medium'}).format(time)
    : '未记录';
};
const formatProvider = provider=>({
  ...provider, protocol:provider.provider, url:provider.base_url, hasKey:provider.has_api_key,
  initial:provider.name?.trim().charAt(0).toUpperCase()||'S', color:colors[provider.type]||'slate',
});
const formatCheck = event=>({
  id:event.id, time:formatTime(event.checked_at), modelId:event.model_id, modelName:event.model_name,
  model:event.model, providerName:event.provider_name, status:event.status, latency:event.elapsed_ms,
  httpStatus:event.http_status, inferenceVerified:event.inference_verified, message:event.message,
  stale:event.stale,
});
export function toCatalog(payload){
  return {
    providers:payload.providers.map(formatProvider),
    models:payload.models.map(model=>({
      ...model, providerId:model.provider_id, caps:model.capabilities, output:model.max_output_tokens,
      timeout:model.timeout_s, checked:model.check ? formatTime(model.check.checked_at) : null,
      latency:model.check?.elapsed_ms??null, error:model.check?.message,
    })),
    defaultModel:payload.default_model_id, roles:payload.roles,
    logs:[...payload.checks].sort((a,b)=>String(b.checked_at).localeCompare(String(a.checked_at))).map(formatCheck),
  };
}
export function validateEndpoint(value){
  try{
    const url=new URL(value);
    const loopback=['localhost','127.0.0.1','[::1]'].includes(url.hostname);
    return (url.protocol==='https:'||url.protocol==='http:'&&loopback)
      && !url.username&&!url.password&&!url.search&&!url.hash;
  }catch{return false;}
}
let catalogUnavailable=false;
export function isModelApiAvailable(state){
  if(state?.features?.model_api===false)return false;
  return !catalogUnavailable;
}
export async function catalogFetch(path,{method='GET',body,credential=false,external=false}={}){
  if(path==='/catalog'&&globalThis.__TIERACT_FEATURES__?.model_api===false){
    catalogUnavailable=true;
    const error=new Error('当前工作区尚未启用模型目录。');
    error.status=404;error.unsupported=true;
    throw error;
  }
  const response=await workspaceFetch((external?'':'/api/model-api')+path,{
    method,...(body===undefined?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),
  });
  const payload=await response.json().catch(()=>null);
  if(!response.ok){
    if(response.status===404&&(path==='/catalog'||payload?.detail==='Not Found')){
      if(path==='/catalog')catalogUnavailable=true;
      const error=new Error('当前工作区尚未启用模型目录。');
      error.status=404;error.unsupported=true;
      throw error;
    }
    if(payload?.executed===false || payload?.detail?.executed===false){
      throw new Error('工作区暂未就绪，本次操作未执行。请在工作区就绪后重试。');
    }
    const detail=payload?.detail;
    const message=!credential&&typeof detail==='string'&&detail.length<=280 ? detail : null;
    const error=new Error(message|| (response.status===409
      ? '配置已变更或工作区正在运行，请刷新后复核。'
      : '操作失败（HTTP '+response.status+'）。请检查输入和工作区状态。'));
    error.status=response.status;
    throw error;
  }
  if(path==='/catalog')catalogUnavailable=false;
  return payload;
}
