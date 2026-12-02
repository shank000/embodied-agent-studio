/* Presentation only: never change input values, links, data attributes or records. */
import {UI_COPY} from './ui-copy-catalog.js';
const labels=new Map([
  ['Harness','执行框架'],['Agent Harness','Agent 执行框架'],['配置 Agent Harness','配置执行框架'],
  ['应用 Harness 与模型','应用配置'],['模型连接与 Router','模型连接与路由'],
  ['墙钟预算 / 秒','最长运行时间 / 秒'],['仿真预算 / 秒','仿真时长上限 / 秒'],
  ['单动作执行保护 · 墙钟时间','单次动作时限'],['录制与任务预算','录制与运行限制'],
  ['录制、预算与执行保护','录制与运行限制'],['Seed','随机种子'],
  ['先冻结评测协议，再比较版本','设置评测方案'],['冻结为新协议','保存评测方案'],
  ['已冻结协议','已保存方案'],['协议名称','方案名称'],['验证后晋升','采用更优版本'],
  ['校验并晋升候选','验证并采用'],['配置此版本的运行时凭据','配置此版本的访问密钥'],
  ['校验并应用','检查并应用'],['下载完整 episode ↗','下载实验记录 ↗'],
  ['来源自动核对','参考数据更新'],['核对证据','更新记录'],
  ['环境与任务的接口与验收状态','环境状态'],['查看完整诊断','查看错误详情'],
  ['概率 Router','模型路由'],['启用 Router','启用模型路由'],['验证 Router 连接','检查模型连接'],
  ['原生相机观察','相机观察'],['完整证据','实验详情'],
  ['外部 checkpoint SHA256','外部模型校验（可选）'],
  ['响应码','连接'],['HTTP不可达','服务暂不可用'],['HTTP状态未知','连接待确认'],
  ['用量与回放','用量与回放'],['墙钟耗时','实际耗时'],['墙钟时间','实际时间']
]);
const kinds={method:'方法版本',protocol:'评测方案',policy:'选择策略',job:'实验任务',plan:'实验计划',dataset:'数据集'};
function recordLabel(id,kind){
  const prefix=kinds[kind]||'实验记录';
  const suffix=String(id).split('-').at(-1)||String(id);
  return `${prefix} #${suffix.slice(-6).toLowerCase()}`;
}
export function httpMessage(status){
  const code=Number(status);
  if(code>=200&&code<300)return '连接正常';
  if(code===400||code===422)return '提交内容未通过校验';
  if(code===401)return '登录或访问凭据已失效，请重新验证';
  if(code===403)return '当前账号没有此操作的权限';
  if(code===404)return '所需资源暂时不可用';
  if(code===408||code===504)return '服务响应超时，请刷新确认当前状态';
  if(code===409)return '当前状态已变化，请刷新后重试';
  if(code===413)return '提交内容过大，请减少内容后重试';
  if(code===429)return '请求较多，请稍后重试';
  if(code>=500)return '服务暂时无法连接，请稍后刷新状态';
  return '请求未完成，请检查连接后重试';
}
export function productText(value){
  if(typeof value!=='string'||!value.trim())return value;
  const trimmed=value.trim();
  if(UI_COPY.has(trimmed))return value.replace(trimmed,UI_COPY.get(trimmed));
  if(labels.has(trimmed))return value.replace(trimmed,labels.get(trimmed));
  let result=value
    .replace(/接口返回\s*\d{3}[，,]\s*没有有效\s*JSON[。.]?/gi,'服务返回的内容暂时无法读取。')
    .replace(/请求失败\s*[（(]\s*(\d{3})\s*[）)]/g,(_,code)=>httpMessage(code))
    .replace(/服务未返回\s*JSON\s*[（(]\s*HTTP\s*\d{3}\s*[）)]/gi,'服务返回的内容暂时无法读取')
    .replace(/\b(?:HTTPError|HTTPStatusError)\s*[:：]?\s*(\d{3})\b/gi,(_,code)=>httpMessage(code))
    .replace(/\bHTTP(?:\s+(?:status|error))?\s*[:：]?\s*(\d{3})\b/gi,(_,code)=>httpMessage(code))
    .replace(/(?:状态码|响应码|错误码)\s*[:：=]?\s*(\d{3})\b/g,(_,code)=>httpMessage(code))
    .replace(/(?:SHA[- ]?256|SHA[- ]?1|MD5|哈希值?|校验哈希|fingerprint|ETag)\s*[:：=]?\s*["']?[a-f\d]{8,128}["']?/gi,'')
    .replace(/\b(?:method|protocol|policy|job|plan|dataset)-[a-f\d]{16,64}\b/gi,id=>recordLabel(id,id.split('-')[0].toLowerCase()))
    .replace(/\b\d{8}T\d{6}-[a-f\d]{8,16}\b/gi,id=>recordLabel(id,'run'))
    .replace(/\b[a-f\d]{32,128}\b/gi,'')
    .replace(/\b(?:ReadTimeout|ConnectTimeout|TimeoutError|signal timed out)\b/gi,'连接超时')
    .replace(/\b(?:ConnectError|ECONNREFUSED|Failed to fetch|NetworkError)\b/gi,'无法连接服务')
    .replace(/\bJSONDecodeError\b/g,'服务返回的内容暂时无法读取')
    .replace(/^请求失败\s+(?=(?:提交内容未通过校验|登录或访问凭据已失效|当前账号没有此操作的权限|所需资源暂时不可用|服务响应超时|当前状态已变化|提交内容过大|请求较多|服务暂时无法连接))\s*/,'')
    .replace(/墙钟预算/g,'运行时限').replace(/墙钟耗时/g,'实际耗时')
    .replace(/评价契约/g,'评测标准').replace(/物理契约/g,'仿真配置')
    .replace(/服务未返回 JSON/g,'服务返回的内容暂时无法读取');
  // Keep the human explanation before a Python stack trace; raw diagnostics remain in records.
  if(/Traceback \(most recent call last\):/.test(result)){
    result=result.split(/Traceback \(most recent call last\):/)[0].trim()||'操作未完成，请刷新确认状态；如持续失败，请联系维护人员。';
  }
  if(result!==value)result=result.replace(/\s*[/|·]\s*(?=$|[）)])/g,'').replace(/[（(]\s*[）)]/g,'').replace(/ {2,}/g,' ').trim();
  return result;
}

export function installProductCopy(doc=document){
  const root=doc.body;
  if(!root||root.dataset.productCopy==='ready')return ()=>{};
  root.dataset.productCopy='ready';
  const excluded='script,style,textarea,input,pre,code,[contenteditable=true],[data-product-copy=raw],.run-task-summary,.run-list-item>strong,#result-task-text,#result-delete-name,#rsi-run-subgoal,#hp-task-description,#hp-model-response p,#scene-description,#evaluation-criterion,#comparison-criterion';
  const clean=node=>{
    if(node.nodeType===3){
      if(node.parentElement?.closest(excluded))return;
      let next=productText(node.nodeValue);
      // Older deployed pages may use unlabelled metadata. Scope these rules to metadata cells.
      if(node.parentElement?.closest('.benchmark-revision'))next=next.replace(/\s*\/\s*[a-f\d]{12,64}\b/gi,'');
      if(node.parentElement?.matches('.service-item td:last-child')&&/^\s*\d{3}\s*$/.test(next))next=httpMessage(next.trim());
      if(next!==node.nodeValue)node.nodeValue=next;
      return;
    }
    if(node.nodeType!==1||node.matches(excluded)||node.closest('[contenteditable=true]'))return;
    for(const name of ['title','aria-label','placeholder']){
      const before=node.getAttribute(name);if(before){const after=productText(before);if(before!==after)node.setAttribute(name,after);}
    }
    // Values of controls, even options containing raw method IDs, are never touched.
    for(const child of [...node.childNodes])clean(child);
  };
  clean(root);
  const Observer=doc.defaultView?.MutationObserver;
  if(!Observer)return ()=>{};
  const observer=new Observer(records=>{
    const pending=new Set();
    for(const change of records){
      if(change.type==='childList')for(const node of change.addedNodes)pending.add(node);
      else pending.add(change.target);
    }
    // Process changed subtrees only; avoid rescanning the application on every poll.
    for(const node of pending)if(node.isConnected)clean(node);
  });
  observer.observe(root,{childList:true,characterData:true,subtree:true,attributes:true,attributeFilter:['title','aria-label','placeholder']});
  return ()=>observer.disconnect();
}
