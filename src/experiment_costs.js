import {workspaceFetch as fetch} from './connection_state.js';
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=n=>Number.isFinite(n)?`$${n.toFixed(6)}`:'未完整估算';
const categories={compute:'计算 / GPU',storage:'存储',tool:'外部工具',network:'网络',human:'人工',other:'其他'};
const evidenceLabels={price_estimate:'按用量与价格估算',actual_invoice:'已登记账单',subscription_reference:'订阅 API 等价参考',local_no_api_fee:'本地调用（API费用为零）',unknown:'证据类型未记录'};
const phases={agent:'Agent',agent_inference:'Agent 推理',planning:'规划',policy:'策略模型',policy_inference:'策略推理',decision:'决策器',recovery:'故障修复与重试',repair_diagnosis:'故障诊断'};

function costAmount(cost,reference=false,excludedCalls=0){
  cost=cost||{};
  const prefix=reference?'reference_':'', full=cost[prefix+'amount_usd'], known=cost['known_'+prefix+'amount_usd'];
  if(Number.isFinite(full))return money(full);
  if(!reference&&cost.reference_calls&&!cost.billable_calls&&!cost.local_calls)return '不适用（订阅调用）';
  if(Number.isFinite(cost[prefix+'amount_min_usd'])&&Number.isFinite(cost[prefix+'amount_max_usd']))return `${money(cost[prefix+'amount_min_usd'])}～${money(cost[prefix+'amount_max_usd'])}（估算范围）`;
  if(sourceAmountAvailable({cost},reference,excludedCalls))return `已知部分 ${money(known)}（未完整估算）`;
  return '未完整估算';
}

function measuredValue(row,field,usageComplete){
  const value=row['known_'+field], count=row['known_'+field+'_calls']??(usageComplete&&field!=='inference_s'?row.calls:null);
  if(!Number.isFinite(value)||count===0)return '未返回';
  if(count==null&&value===0)return '未知（覆盖未记录）';
  const formatted=field==='inference_s'?`${value.toFixed(2)} s`:String(value);
  return count===row.calls?formatted:`已知 ${formatted}`;
}

function sourceAmountAvailable(row,reference,excludedCalls=0){
  const cost=row.cost||{}, prefix=reference?'reference_':'';
  if(cost['known_'+prefix+'amount_available']!=null)return cost['known_'+prefix+'amount_available'];
  if(cost['known_'+prefix+'amount_usd']>0||(!excludedCalls&&cost.total_calls>0&&Number.isFinite(cost[prefix+'amount_usd'])))return true;
  const apiCalls=(cost.billable_calls||0)+(cost.local_calls||0), referenceCalls=cost.reference_calls||0;
  const sameSide=reference?referenceCalls>0&&!apiCalls:apiCalls>0&&!referenceCalls&&!cost.has_reference;
  return sameSide&&(cost.priced_calls||0)>Math.max(cost.excluded_calls||0,excludedCalls);
}

function sourceHasEvidence(row,kind){
  const cost=row.cost||{};
  return cost.evidence_type===kind||Object.hasOwn(cost.evidence_totals||{},kind);
}

export function costSourceMarkup(row,usageComplete=false,excludedCalls=0){
  const coverage=`输入 ${row.known_input_tokens_calls??(usageComplete?row.calls:'未知')} / ${row.calls} 次 / 输出 ${row.known_output_tokens_calls??(usageComplete?row.calls:'未知')} / ${row.calls} 次`;
  return `<tr role="row"><td role="cell"><span class="cost-cell-label" aria-hidden="true">调用环节 / 模型</span>${esc(phases[row.phase]||row.phase)}<small>${esc(row.provider)} / ${esc(row.model)}</small></td><td role="cell"><span class="cost-cell-label" aria-hidden="true">调用与失败</span>${row.calls} 次<small>失败 / 取消 ${row.failed_calls} 次</small></td><td role="cell"><span class="cost-cell-label" aria-hidden="true">已知用量与耗时</span>输入 ${measuredValue(row,'input_tokens',usageComplete)} / 输出 ${measuredValue(row,'output_tokens',usageComplete)}<small>用量覆盖：${coverage}</small><small>累计调用 ${measuredValue(row,'inference_s',false)}</small></td><td role="cell"><span class="cost-cell-label" aria-hidden="true">已知 API 金额</span>${costAmount(row.cost,false,excludedCalls)}${row.cost?.reference_calls?`<small>订阅等价参考 ${costAmount(row.cost,true,excludedCalls)}</small>`:''}</td></tr>`;
}

export function renderExperimentCosts(root,analysis){
  if(!root)return;const data=analysis.cost_attribution;if(!data){root.hidden=true;return;}root.hidden=false;
  if(root.dataset.runId!==analysis.run_id){
    root.dataset.runId=analysis.run_id;
    root.innerHTML=`<h3>成本来源与非模型开销</h3><p class="expense-total"></p><p class="research-note expense-note"></p><div class="expense-coverage"></div><div class="result-table-wrap"><table class="result-table cost-source-table" role="table"><thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">调用环节 / 模型</th><th scope="col" role="columnheader">调用与失败</th><th scope="col" role="columnheader">已知用量与耗时</th><th scope="col" role="columnheader">已知 API 金额</th></tr></thead><tbody class="expense-sources" role="rowgroup"></tbody></table></div><p class="research-note">耗时含网络与排队；修复、重试和多模型调用分别归因。</p><div class="expense-entries"></div><details><summary>登记其他成本 / 按数量 × 单价计算</summary><p class="research-note">仅登记上方模型 API 费用以外的项目；单位和 USD 单价以账单、云服务计量或明确估算为依据。</p><form class="expense-form"><label>成本类别<select name="category">${Object.entries(categories).map(([key,label])=>`<option value="${key}">${label}</option>`).join('')}</select></label><label>项目名称<input name="name" required maxlength="200" placeholder="例如：GPU 实例"></label><label>数量<input name="quantity" type="number" step="any" min="0.000001" required></label><label>计量单位<input name="unit" required maxlength="40" placeholder="小时 / GB·月 / 次"></label><label>单价 / USD<input name="unit_price_usd" type="number" step="any" min="0" required></label><label>计价依据<input name="source" required maxlength="1000" placeholder="账单或单价来源"></label><label>费用依据<select name="evidence_type"><option value="price_estimate">价格估算</option><option value="actual_invoice">实际账单</option></select></label><label>账单编号<input name="source_invoice_id" maxlength="200" placeholder="账单或资源费用编号"></label><label>分摊标识 / 可选<input name="allocation_key" maxlength="200" placeholder="同一费用的唯一分摊项"></label><label>分摊规则 / 可选<input name="allocation_rule" maxlength="1000" placeholder="例如：实例预留 2 小时中的 20 分钟"></label><label class="wide">原因与说明<input name="note" maxlength="2000" placeholder="例如：渲染、训练、失败后的重新运行"></label><button class="secondary small" type="submit">记录成本</button><p class="expense-message" role="status"></p></form></details><details><summary>训练数据与评估接口</summary><p class="research-note">按已记录的观察、动作和原生评价导出，未知概率与缺失观察不补造。特权评价仅用于奖励或 critic。</p><a class="secondary small" href="/api/runs/${encodeURIComponent(analysis.run_id)}/training">导出逐轮训练数据 ↗</a> <a class="secondary small" href="/api/runs/${encodeURIComponent(analysis.run_id)}/bundle">下载完整 episode 与图像 ↗</a></details>`;
    const form=root.querySelector('form');const runId=analysis.run_id;
    async function mutate(path,body){
      const response=await fetch(`/api/runs/${encodeURIComponent(runId)}/${path}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const result=await response.json();if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'成本参数无效，请检查数量和单价。');
      const refreshed=await fetch(`/api/runs/${encodeURIComponent(runId)}/analysis`);if(!refreshed.ok)throw new Error('成本已记录，但分析刷新失败，请刷新结果。');const updated=await refreshed.json();if(root.dataset.runId===runId)renderExperimentCosts(root,updated);
    }
    form.onsubmit=async event=>{event.preventDefault();const button=form.querySelector('button');button.disabled=true;const message=root.querySelector('.expense-message');try{const body=Object.fromEntries(new FormData(form));for(const key of ['source_invoice_id','allocation_key','allocation_rule'])if(!body[key])delete body[key];body.quantity=Number(body.quantity);body.unit_price_usd=Number(body.unit_price_usd);await mutate('expenses',body);form.reset();message.textContent='已记录。';}catch(error){message.textContent=error.message;}finally{button.disabled=false;}};
    root._voidExpense=async (id,button)=>{button.disabled=true;try{await mutate(`expenses/${encodeURIComponent(id)}/void`,{});}catch(error){root.querySelector('.expense-message').textContent=error.message;button.disabled=false;}};
  }
  const nonModelAvailable=data.non_model_amount_available??(data.non_model_amount_usd>0||Object.keys(data.non_model_by_category||{}).length>0||Object.keys(data.non_model_evidence_totals||{}).length>0);
  const totalAvailable=data.known_total_available??(nonModelAvailable||data.known_total_usd>0||(data.sources||[]).some(row=>sourceAmountAvailable(row,false,data.coverage_details?.excluded_inclusive_calls??0)));
  root.querySelector('.expense-total').textContent=`已记录成本${data.coverage_details?.missing_price_or_usage_calls?'（仅已知部分）':'合计'} ${totalAvailable?money(data.known_total_usd):'未完整估算'} / 其中非模型开销 ${nonModelAvailable?money(data.non_model_amount_usd):'未登记'}`;
  root.querySelector('.expense-note').textContent=data.note;
  root.querySelector('.expense-coverage').innerHTML=costCoverageMarkup(data);
  const usageComplete=data.coverage_details?.calls>0&&data.coverage_details.known_usage_calls===data.coverage_details.calls;
  root.querySelector('.expense-sources').innerHTML=(data.sources||[]).map(row=>costSourceMarkup(row,usageComplete,data.coverage_details?.excluded_inclusive_calls??0)).join('')||'<tr><td colspan="4">没有可分解的模型调用；批量实验请打开子实验。</td></tr>';
  const entries=root.querySelector('.expense-entries');entries.replaceChildren();
  for(const entry of data.expenses||[]){const line=document.createElement('p');line.className='research-note';line.textContent=`${categories[entry.category]} / ${entry.name}：${entry.quantity} ${entry.unit} × ${money(entry.unit_price_usd)} = ${money(entry.amount_usd)} / ${evidenceLabels[entry.evidence_type||'price_estimate']} / ${entry.source}${entry.source_invoice_id?` / 账单 ${entry.source_invoice_id}`:''}${entry.allocation_rule?` / 分摊 ${entry.allocation_rule}`:''}${entry.note?` / ${entry.note}`:''}${entry.voided?' / 已作废':''}`;if(!entry.voided){const button=document.createElement('button');button.className='text-button';button.type='button';button.textContent='作废';button.onclick=()=>root._voidExpense(entry.id,button);line.append(button);}entries.append(line);}
}

export function costCoverageMarkup(data){
  const coverage=data.coverage_details||{}, evidence=data.evidence_totals||{}, extra=data.non_model_evidence_totals||{};
  const lines=Object.entries(evidence).map(([kind,amount])=>{
    const reference=kind==='subscription_reference', field=reference?'known_reference_amount':'known_amount', value=amount[field+'_usd'];
    const available=amount[field+'_available']??(value>0||(data.sources||[]).some(row=>sourceHasEvidence(row,kind)&&sourceAmountAvailable(row,reference,coverage.excluded_inclusive_calls??0)));
    const missing=Object.hasOwn(amount,'missing_calls')?amount.missing_calls:(Object.keys(evidence).length===1?coverage.missing_price_or_usage_calls??null:coverage.missing_price_or_usage_calls===0?0:null);
    const label=missing===0?money(value):`已知部分 ${money(value)}（${missing==null?'覆盖未知':'未完整估算'}）`;
    return `<li>${esc(evidenceLabels[kind]||kind)}：${available?label:'未完整估算'}</li>`;
  });
  for(const [kind,amount] of Object.entries(extra))lines.push(`<li>非模型 / ${esc(evidenceLabels[kind]||kind)}：${money(amount)}</li>`);
  return `<div class="routing-evidence"><strong>计量覆盖与费用依据</strong><p>调用 ${coverage.calls??0} 次 / 有路由明细 ${coverage.routing_reported_calls??0} 次 / 输入/输出用量完整 ${coverage.known_usage_calls??0} 次 / 价格或用量缺失 ${coverage.missing_price_or_usage_calls??0} 次</p>${coverage.excluded_inclusive_calls?`<p>${coverage.excluded_inclusive_calls} 个子调用已包含在父调用费用中，未重复计入。</p>`:''}${lines.length?`<ul>${lines.join('')}</ul>`:''}<p>${coverage.unmetered_categories?.length?`尚未登记：${coverage.unmetered_categories.map(x=>esc(categories[x]||x)).join('、')}。`:'已登记项目仍需核对覆盖范围。'}API 单价估算、实际账单和订阅等价参考分别展示。</p>${data.warnings?.length?`<ul>${data.warnings.map(w=>`<li>${esc(w)}</li>`).join('')}</ul>`:''}</div>`;
}
