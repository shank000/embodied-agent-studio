// Capability metadata and a successful inference are different pieces of evidence.
// Keep result presentation consistent for a single model and Router targets.
function checkStatus(check){
  if(check.provider==='codex'&&check.status==='ok'&&!check.http_status&&check.inference_verified!==true)return 'warning';
  return check.status;
}
export function connectionOutcome(result){
  const checks=Array.isArray(result?.checks)?result.checks:[];
  const active=checks.filter(check=>check.status!=='skipped');
  const failed=active.filter(check=>check.status==='error').length;
  const passed=active.filter(check=>checkStatus(check)==='ok').length;
  const pending=active.length-passed;
  if(!checks.length&&result?.ok===false)return {status:'error',label:'连接验证失败',summary:'连接验证失败，请稍后重试。'};
  if(failed)return {status:'error',label:'连接验证失败',summary:`${failed} 项连接未通过${passed?`，${passed} 项已通过`:''}。`};
  if(pending||!active.length)return {status:'warning',label:'连接尚未验证',summary:passed?`${passed} 项已通过，${pending} 项尚未完成验证。`:'尚未完成连接验证，请查看下方说明。'};
  return {status:'ok',label:'推理连接已验证',summary:'模型连接验证通过。'};
}

export function diagnosticMessage(value){
  return String(value||'')
    .replace(/（HTTP\s*\d{3}）/gi,'')
    .replace(/HTTP\s*\d{3}/gi,'服务响应异常')
    .replace(/本机或内网地址只能在实际工作区内验证。/g,'请在当前工作区重试连接验证。')
    .replace(/验证不会读取已保存的密钥，请重新输入后验证。/g,'请为当前模型服务配置密钥。');
}

export function verifiedModelText(check){
  return check.inference_verified && check.resolved_model && check.resolved_model!==check.model
    ? '实际响应模型 · '+check.resolved_model : '';
}

export function renderConnectionResult(root,result){
  const doc=root.ownerDocument,outcome=connectionOutcome(result);
  root.hidden=false;root.replaceChildren();root.dataset.status=outcome.status;
  const summary=doc.createElement('strong');summary.className='connection-validation-summary';
  summary.dataset.status=outcome.status;
  summary.textContent=result?.checks?.length?outcome.summary:diagnosticMessage(result?.summary)||outcome.summary;
  root.append(summary);
  const checks=Array.isArray(result?.checks)?result.checks:[];
  if(!checks.length)return outcome;
  const list=doc.createElement('ul');list.className='connection-validation-list';
  for(const check of checks){
    const status=checkStatus(check);
    const item=doc.createElement('li');item.className='connection-check';item.dataset.status=status||'warning';
    const state=doc.createElement('span');state.className='connection-check-state';
    state.textContent=({ok:'已通过',warning:'未完成',error:'未通过',skipped:'无需验证'})[status]||'未确认';
    const copy=doc.createElement('div');copy.className='connection-check-copy';
    const title=doc.createElement('strong'),label=check.label||check.model||'模型';
    title.textContent=check.model&&check.model!==label?`${label} · ${check.model}`:label;
    const message=doc.createElement('span');message.textContent=diagnosticMessage(check.message);
    copy.append(title,message);
    const resolved=verifiedModelText(check);
    if(resolved){const actual=doc.createElement('small');actual.textContent=resolved;copy.append(actual);}
    item.append(state,copy);
    if(Number.isFinite(check.elapsed_ms)){
      const elapsed=doc.createElement('small');elapsed.textContent=`用时 ${(check.elapsed_ms/1000).toLocaleString('zh-CN',{maximumFractionDigits:2})} 秒`;
      item.append(elapsed);
    }
    list.append(item);
  }
  root.append(list);return outcome;
}

// Epochs also reject an A → B → A edit while A's old request is still pending.
// Payloads, including credentials, are not persisted in DOM or browser storage.
export function createDiagnosticEpoch(){
  let epoch=0;
  return {invalidate:()=>++epoch,begin:()=>++epoch,current:ticket=>ticket===epoch};
}
