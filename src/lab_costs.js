import {publicModelEstimate,qwenPublicEstimate,qwenPriceSource,qwenTokenPlanUsageSource} from './lab_qwen_price.js';
import {addMoney,clearMoney,emptyMoney,moneyEntry,officialPriceUrl,savedMoney,showMoney} from './lab_price_display.js';
export {attachLabPriceContext} from './lab_qwen_price.js';
const snapshots=new WeakMap();
const numeric=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0;
function matchesAggregateModel(call){
  const models=call.model_usage_models??(call.cli_model_usage&&Object.keys(call.cli_model_usage));
  if(models==null)return true;
  const model=call.routing?.resolved_model||call.model||call.requested_model;
  return Boolean(model&&Array.isArray(models)&&models.length&&models.every(name=>name===model));
}
export function callCostSummary(data){
  const calls=[...(data?.preparation_calls||[]),...(data?.rounds||[]).flatMap(row=>(row.calls||[]).map(call=>({...call,run_id:call.run_id||row.run_id||data.run_id}))),...(data?.session_calls||[])];
  const requestCalls=[],sessionCalls=[],seen=new Set();
  for(const call of calls){
    if(!call)continue;
    const run=call.run_id||data?.run_id||'';
    const key=call.call_id?JSON.stringify([run,call.call_id]):null;
    if(key&&seen.has(key))continue;
    if(key)seen.add(key);
    (call.usage_scope==='harness_session'?sessionCalls:requestCalls).push(call);
  }
  let amount=0,priced=0,missing=0,pending=0,count=0,referenceAmount=0,referenceCalls=0;
  const official={calls:0,bounded:0,usdLow:0,usdHigh:0,cnyLow:0,cnyHigh:0};
  let storedAmount=0,storedCalls=0,partial=0,missingPrice=0,missingUsage=0,sessionOnly=0,knownQuotes=0;
  let reported=0,publicEstimates=0,serviceEstimates=0,configuredEstimates=0,ranged=0,modelReferences=0;
  let tokenPlanCalls=0,tokenPlanUsageCalls=0,rateEstimates=0,referenceConfiguredEstimates=0;
  const money=emptyMoney(),referenceMoney=emptyMoney(),sources=new Set();
  const meteredRuns=new Map();
  function rememberMeteredRequest(run,harness){
    if(!meteredRuns.has(run))meteredRuns.set(run,new Set());
    meteredRuns.get(run).add(harness||'');
  }
  function hasMeteredRequest(run,harness){
    const scopes=meteredRuns.get(run);
    return scopes?.size&&(!harness||scopes.has('')||scopes.has(harness));
  }
  function rememberReference(entry,kind,source,configured=false){
    addMoney(referenceMoney,entry);
    referenceAmount+=entry.usdLow;referenceCalls++;
    if(kind==='public_model_reference')modelReferences++;
    if(kind==='price_estimate')rateEstimates++;
    if(configured)referenceConfiguredEstimates++;
    if(source)sources.add(source);
  }
  for(const call of [...requestCalls,...sessionCalls]){
    const run=call.run_id||data?.run_id||'';
    const session=call.usage_scope==='harness_session';
    const meteredRequest=!session&&call.usage_scope!=='harness_turn';
    const cost=call?.cost;if(call?.billing_scope==='included'||cost?.excluded_from_total)continue;count++;
    const tokenPlan=call.frozenTokenPlan===true;
    if(tokenPlan){
      tokenPlanCalls++;
      sources.add(qwenTokenPlanUsageSource);
      if(call.status!=='running'&&call.usage_scope==='request'){
        const usage=call.usage;
        if(numeric(usage?.input_tokens??usage?.prompt_tokens??call.input_tokens)&&
          numeric(usage?.output_tokens??usage?.completion_tokens??call.output_tokens))tokenPlanUsageCalls++;
        else {missing++;missingUsage++;}
      }
    }
    // A CLI session can include the same provider traffic as detailed records.
    const overlaps=session&&hasMeteredRequest(run,call.harness);
    const providerReceipt=cost?.evidence_type==='provider_reported_charge';
    if(overlaps&&!providerReceipt){
      if(call.status==='running')pending++;
      continue;
    }
    const source=officialPriceUrl(call.pricing?.source_url||cost?.source_url);
    const referenceOnly=['public_model_reference','subscription_reference'].includes(cost?.evidence_type);
    const archivedReference=!overlaps&&(cost?.has_reference||referenceOnly)?savedMoney(cost,true):null;
    if(archivedReference)rememberReference(archivedReference,cost.evidence_type,source);
    const recorded=referenceOnly||tokenPlan&&!providerReceipt?null:savedMoney(cost||{});
    const hasStored=recorded!==null,value=recorded?.usdLow;
    if(meteredRequest&&(archivedReference||hasStored))rememberMeteredRequest(run,call.harness);
    if(archivedReference&&!hasStored)continue;
    const estimate=qwenPublicEstimate(call);
    // Preserve any recorded charge/custom tariff. Reuse the native CNY tariff
    // for a matching, complete official USD snapshot only when amounts agree.
    const samePublicCost=hasStored && cost?.evidence_type==='price_estimate' && !estimate?.bounded &&
      cost.status==='complete' && call.pricing?.basis!=='user_configured_snapshot' &&
      Math.abs(value-(estimate?.usdLow??Infinity))<1e-9;
    if(estimate&&(!hasStored||samePublicCost)){
      if(meteredRequest)rememberMeteredRequest(run,call.harness);
      official.calls++;
      for(const key of ['usdLow','usdHigh','cnyLow','cnyHigh'])official[key]+=estimate[key];
      amount+=estimate.usdLow;
      addMoney(money,moneyEntry(estimate.usdLow,estimate.usdHigh,estimate.cnyLow,estimate.cnyHigh));
      sources.add(qwenPriceSource);
      if(estimate.bounded){official.bounded++;missing++;}else priced++;
    }else if(hasStored){
      amount+=value;storedAmount+=value;storedCalls++;
      addMoney(money,recorded);
      if(cost.evidence_type==='provider_reported_charge')reported++;
      else if(cost.evidence_type==='service_published_estimate')serviceEstimates++;
      else if((cost.basis||call.pricing?.basis)==='user_configured_snapshot')configuredEstimates++;
      else if(cost.evidence_type==='price_estimate'&&source)publicEstimates++;
      if(source)sources.add(source);
      if(recorded.usdHigh>recorded.usdLow||recorded.cnyHigh>recorded.cnyLow){ranged++;missing++;}
      else if(cost?.status==='partial'){partial++;missing++;}else priced++;
    }else if(call.status==='running')pending++;
    else if(!archivedReference){
      const estimate=matchesAggregateModel(call)?publicModelEstimate(call):null;
      const reference=estimate?moneyEntry(estimate.usdLow,estimate.usdHigh,estimate.cnyLow,estimate.cnyHigh):null;
      if(reference){
        if(meteredRequest)rememberMeteredRequest(run,call.harness);
        rememberReference(reference,estimate.kind,officialPriceUrl(estimate.sourceUrl),estimate.configured);
        continue;
      }
      if(tokenPlan)continue;
      missing++;
      if(source&&call.pricing?.status==='ready'){sources.add(source);knownQuotes++;}
      const usage=call.usage;
      if(!numeric(usage?.input_tokens??usage?.prompt_tokens??call.input_tokens)||
          !numeric(usage?.output_tokens??usage?.completion_tokens??call.output_tokens))missingUsage++;
      else if(call.usage_scope==='harness_session')sessionOnly++;
      else missingPrice++;
    }
  }
  return {amount,priced,missing,pending,calls:count,referenceAmount,referenceCalls,
    official,storedAmount,storedCalls,partial,missingPrice,missingUsage,sessionOnly,knownQuotes,money,referenceMoney,reported,publicEstimates,
    serviceEstimates,configuredEstimates,ranged,modelReferences,rateEstimates,referenceConfiguredEstimates,tokenPlanCalls,tokenPlanUsageCalls,sources:[...sources]};
}
export function publishLabCosts(doc,snapshot){snapshots.set(doc,snapshot);doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:lab-costs',{detail:snapshot}));}
export const labCostsFor=doc=>snapshots.get(doc);

export function costGapFacts(cost,{terminal=false,compact=false}={}){
  const pending=cost.pending||0,unsettled=(cost.unsettled||0)+(terminal?pending:0);
  return [
    !terminal&&pending?`${pending} 条进行中`:null,
    cost.missingUsage?`${cost.missingUsage} 条缺少用量`:null,
    cost.sessionOnly?`${cost.sessionOnly} 条仅有会话汇总${compact?'':'，缺少逐请求计价明细'}`:null,
    cost.missingPrice?`${cost.missingPrice} 条缺少适用计价依据`:null,
    unsettled?`${unsettled} 条结束状态未归档`:null,
  ].filter(Boolean);
}

export function referenceCostMoney(cost){
  if(!cost?.referenceCalls)return null;
  return cost.referenceMoney?.entries?cost.referenceMoney:moneyEntry(cost.referenceAmount,cost.referenceAmount,null,null);
}

// Keep the same archived/live priority in the task list and statistics.
export function resolveAttemptCost(attempt,summary,active){
  const stored=attempt.cost||{};
  const referenceOnly=['public_model_reference','subscription_reference'].includes(stored.evidence_type);
  const saved=referenceOnly?null:savedMoney(stored);
  const live=summary?.money?.entries?summary.money:summary?.priced>0&&numeric(summary.amount)?moneyEntry(summary.amount,summary.amount,null,null):null;
  const observedReference=referenceCostMoney(summary);
  const savedReference=stored.has_reference||referenceOnly?savedMoney(stored,true):null;
  const matchingNative=saved&&live&&stored.evidence_type!=='provider_reported_charge'&&live.cnyHigh>0&&saved.cnyHigh===0&&
    Math.abs(saved.usdLow-live.usdLow)<1e-9&&Math.abs(saved.usdHigh-live.usdHigh)<1e-9&&!summary.pending&&!summary.missing;
  const useLive=Boolean(live)&&(active||!saved||stored.status!=='complete'||matchingNative);
  return {stored,saved,live,useLive,reference:observedReference||savedReference,observedReference};
}

export function renderTaskCost(cell,attempt,entry){
  const cost=entry?.summary;
  const {stored,saved,live,useLive,reference,observedReference}=resolveAttemptCost(attempt,cost,attempt.active);
  const money=useLive?live:saved;
  const readingSaved=!useLive&&Boolean(saved)||Boolean(reference&&!observedReference);
  const bounded=money&&(money.usdHigh>money.usdLow||money.cnyHigh>money.cnyLow);
  const gap=(readingSaved&&stored.status==='partial')||
    (useLive&&cost.missing>(cost.official?.bounded||0)+(cost.ranged||0))||
    (!money&&reference&&(cost?.missing>0||stored.missing_calls>0));
  const value=cell.querySelector('.monitor-cost-value'),note=cell.querySelector('.monitor-cost-note');
  const extra=cell.querySelector('.monitor-cost-reference');
  let label='',caption='',detail='';
  if(money||reference){
    caption=gap?'部分计价':bounded?'估算范围':entry?.error?'暂未更新':attempt.active?'累计':'';
    if(!money)caption=gap?'部分参考估算':'参考估算';
    detail=money?'此子任务本次执行的已知费用，包含适用的计价估算。':'此金额按可用价格估算，供参考。';
    if(gap)detail+='部分请求的费用尚未确认。';
    if(cost?.pending&&attempt.active)detail+='还有请求尚未返回。';
    if(entry?.error)detail+='调用记录刷新失败，暂显示已有金额。';
  }else if(attempt.pending||attempt.status==='blocked'&&!attempt.run_id){
    label='—';detail='此子任务尚未调用模型。';
  }else if(entry?.error){
    label='暂不可用';detail='调用记录暂时无法读取。';
  }else if(cost?.tokenPlanCalls&&cost.tokenPlanCalls===cost.calls){
    label='套餐用量';detail='Token 用量已单独统计，Credits 扣减以服务商控制台为准。';
  }else if(cost?.missingPrice){
    label='待计价';detail='部分请求已返回 Token，用量对应的计价依据待补齐。';
  }else if(attempt.active){
    label=cost?.missingUsage?'缺少用量':'待返回';detail='等待可用于计价的模型用量。';
  }else if(attempt.done&&attempt.run_id&&!cost){
    label='读取中';detail='正在读取此子任务的调用记录。';
  }else{
    label=cost?.missingUsage?'缺少用量':'未记录';detail='此子任务暂无可用的费用记录。';
  }
  if(!showMoney(value,money||reference)&&value.textContent!==label)value.textContent=label;
  if(note.textContent!==caption)note.textContent=caption;
  if(note.hidden!==!caption)note.hidden=!caption;
  const showReference=showMoney(extra.querySelector('.monitor-reference-value'),money?reference:null);
  if(extra.hidden===showReference)extra.hidden=!showReference;
  if(cell.dataset.costState!==(money||reference?'known':'unavailable'))cell.dataset.costState=money||reference?'known':'unavailable';
  if(cell.title!==detail)cell.title=detail;
}

export function renderLabCostMetric(value,note,cost,{scope='',unloaded=0,terminal=false,compact=false}={}) {
  const official=cost.official||{calls:0,bounded:0},stored=cost.storedCalls??cost.priced;
  const reference=referenceCostMoney(cost),separateEstimate=Boolean(reference&&(stored||official.calls));
  const facts=scope?[scope]:[];
  let shown=null,caption='';
  if(stored||official.calls){
    shown=cost.money||moneyEntry(cost.amount,cost.amount,null,null);
    if(stored&&!compact){
      const missing=cost.missing-(cost.official?.bounded||0)-(cost.ranged||0);
      facts.push(`${stored} 次已计价${missing>0?' / '+missing+' 次费用待确认':''}`);
    }
    if(cost.reported)facts.push(`${cost.reported} 次服务商返回费用`);
    if(cost.publicEstimates)facts.push(`${cost.publicEstimates} 次按官方表价估算`);
    if(cost.serviceEstimates)facts.push(`${cost.serviceEstimates} 次按接入服务公布的单价估算`);
    if(cost.configuredEstimates)facts.push(`${cost.configuredEstimates} 次按配置单价估算`);
    if(official.calls)facts.push(`北京官方表价估算 · ${official.calls} 次`);
    if(official.bounded)facts.push(`${official.bounded} 次缓存读数待核，显示范围`);
    if(cost.ranged)facts.push(`${cost.ranged} 次存在多个适用价档，显示范围`);
  }else if(reference){
    shown=reference;
  }else if(cost.tokenPlanCalls&&cost.tokenPlanCalls===cost.calls)caption='Token Plan 套餐';
  else if(!cost.calls)caption=terminal?'未记录计费调用':'等待首次调用';
  else if(!terminal&&cost.pending&&!cost.missing&&!cost.unsettled)caption='等待用量返回';
  else if(cost.sessionOnly&&!cost.missingUsage&&!cost.missingPrice)caption='仅有会话汇总';
  else if(cost.missingUsage||cost.sessionOnly)caption=terminal?'缺少计费用量':'用量明细待补齐';
  else if(cost.missingPrice)caption='缺少适用计价依据';
  else caption=terminal?'缺少已归档费用':'计价条件待确认';
  if(cost.partial)facts.push(`${cost.partial} 次仅计已知部分`);
  if(!compact){
    const configured=cost.referenceConfiguredEstimates||0;
    const quoted=(cost.rateEstimates||0)-configured;
    if(quoted>0)facts.push(String(quoted)+' 次按已知单价估算');
    if(configured)facts.push(String(configured)+' 次按配置单价估算');
    if(cost.modelReferences)facts.push(String(cost.modelReferences)+' 次同型号公开价参考');
    const subscriptionReferences=cost.referenceCalls-(cost.modelReferences||0)-(cost.rateEstimates||0);
    if(subscriptionReferences>0)facts.push(String(subscriptionReferences)+' 次订阅等价参考');
  }
  if(reference&&!separateEstimate)facts.push('金额为参考估算');
  if(cost.tokenPlanCalls){
    const usage=cost.tokenPlanUsageCalls?`已记录 ${cost.tokenPlanUsageCalls} 次请求的 Token 用量`:'暂无逐请求 Token 用量';
    if(!compact)facts.push(usage);
    facts.push('Credits 扣减以千问控制台为准');
  }
  facts.push(...costGapFacts(cost,{terminal,compact}));
  if(cost.knownQuotes)facts.push(`${cost.knownQuotes} 条已识别官方价目`);
  if(unloaded)facts.push(`${unloaded} 个子任务记录待读取`);
  if(!showMoney(value,shown)){
    if(value.textContent!==caption)value.textContent=caption;
  }
  const message=facts.join(' · ');
  const sources=cost.sources||[];
  const sourceKey=JSON.stringify([message,sources,separateEstimate,compact]);
  if(note.dataset.costSources!==sourceKey){
    note.dataset.costSources=sourceKey;note.textContent=message;
    if(separateEstimate){
      const estimate=note.ownerDocument.createElement('span');estimate.dataset.labEstimate='';
      note.append(message?' · 另有参考估算 ':'另有参考估算 ',estimate);
    }
    const tariffs=sources.filter(source=>source!==qwenTokenPlanUsageSource);
    const links=tariffs.slice(0,compact?1:3).map((source,index)=>[source,tariffs.length>1?'价目 '+String(index+1):'官方价目']);
    if(cost.tokenPlanCalls&&!compact)links.push([qwenTokenPlanUsageSource,'套餐用量规则']);
    for(const [source,label] of links){
      const href=officialPriceUrl(source);
      if(href){const a=note.ownerDocument.createElement('a');a.textContent=label;a.href=href;
        a.target='_blank';a.rel='noopener noreferrer';note.append(' · ',a);}
    }
  }
  if(separateEstimate)showMoney(note.querySelector('[data-lab-estimate]'),reference);
  if(official.calls)note.title='北京地区在线调用公开单价（2026-11-19 核对），实际扣费以服务账单为准。';
  else note.removeAttribute('title');
}

export function renderSavedLabCostMetric(value,note,aggregate){
  delete note.dataset.costSources;note.removeAttribute('title');
  const known=numeric(aggregate?.cost_known_usd)&&(aggregate.cost_known_attempts>0||aggregate.cost_complete===true);
  const money=known?moneyEntry(aggregate.cost_known_usd,aggregate.cost_known_usd,null,null):null;
  if(!showMoney(value,money))value.textContent='等待读取费用记录';
  note.textContent=numeric(aggregate?.cost_unknown_attempts)&&aggregate.cost_unknown_attempts>0?
    `${aggregate.cost_unknown_attempts} 次执行费用待确认`:known?'已保存的累计金额':'等待调用记录';
}
export function renderAttemptCost(host,{jobId,attempt,snapshot,label='当前任务费用',controlKey='current-attempt'}={}){
  if(!host.querySelector('.attempt-cost-value')){
    host.innerHTML='<div class="attempt-cost-heading"><span class="attempt-cost-label"></span><div></div></div><strong class="attempt-cost-value"></strong><small class="attempt-cost-note"></small>';
    host.querySelector('.attempt-cost-heading>div').dataset.currencyControls=controlKey;
  }
  const text=(selector,value)=>{const node=host.querySelector(selector);if(node.textContent!==value)node.textContent=value;};
  const entry=snapshot?.jobId===jobId&&attempt?.run_id?snapshot.runs?.[attempt.run_id]:null;
  const cost=entry?.summary,value=host.querySelector('.attempt-cost-value');
  host.dataset.runId=attempt?.run_id||'';
  const noteNode=host.querySelector('.attempt-cost-note');
  const reference=referenceCostMoney(cost),hasStored=Boolean(cost?.money?.entries||cost?.storedCalls||cost?.official?.calls);
  text('.attempt-cost-label',reference&&!hasStored?label.replace(/费用$/,'费用估算'):label);
  host.querySelector('[data-currency-controls]').hidden=Boolean(cost?.tokenPlanCalls&&cost.tokenPlanCalls===cost.calls&&!reference&&!hasStored);
  let display='等待调用记录',note='仅统计此子任务';
  if(!attempt)display='暂无运行中的任务';
  else if(!attempt.run_id)display=attempt.status==='not_run'?'尚未开始':attempt.active?'等待运行记录':'未记录调用';
  else if(entry?.error&&!cost?.calls){display='费用暂不可用';note='调用记录读取失败，将自动重试';}
  else if(cost&&!cost.calls&&attempt.active===false)display='未记录计费调用';
  else if(cost){
    renderLabCostMetric(value,noteNode,cost,{scope:entry.error?'刷新失败，暂显示上次记录':'',
      terminal:['completed','failed','timed_out','blocked','cancelled','interrupted'].includes(attempt.status)});
    return;
  }
  clearMoney(value);noteNode.removeAttribute('title');delete noteNode.dataset.costSources;text('.attempt-cost-value',display);
  text('.attempt-cost-note',note);
}
