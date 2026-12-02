import test from 'node:test';
import assert from 'node:assert/strict';
import {parseHTML} from 'linkedom';
import {costSourceMarkup,costCoverageMarkup,renderExperimentCosts} from '../src/experiment_costs.js';

const source={phase:'agent',provider:'codex',model:'fixture',calls:1,failed_calls:1,
  known_input_tokens:null,known_output_tokens:null,known_inference_s:null,
  known_input_tokens_calls:0,known_output_tokens_calls:0,known_inference_s_calls:0,
  cost:{amount_usd:null,known_amount_usd:0,known_amount_available:false,
    reference_amount_usd:null,known_reference_amount_usd:0,known_reference_amount_available:false,
    reference_calls:1,billable_calls:0,local_calls:0,missing_calls:1}};

test('failed unmetered subscription source does not render zero usage or zero cost',()=>{
  assert.match(costSourceMarkup({...source,cost:null}),/未完整估算/);
  const html=costSourceMarkup(source);
  assert.match(html,/输入 未返回 \/ 输出 未返回/);
  assert.match(html,/输入 0 \/ 1 次 \/ 输出 0 \/ 1 次/);
  assert.match(html,/累计调用 未返回/);
  assert.match(html,/不适用（订阅调用）/);
  assert.match(html,/订阅等价参考 未完整估算/);
  assert.doesNotMatch(html,/\$0\.000000|输入 0 \/ 输出 0|undefined|NaN/);
});

test('returned zero and partial known zero have different completeness labels',()=>{
  const zero={...source,known_input_tokens:0,known_output_tokens:0,known_input_tokens_calls:1,known_output_tokens_calls:1,
    cost:{...source.cost,reference_calls:0,billable_calls:1,amount_usd:0,known_amount_available:true,missing_calls:0}};
  assert.match(costSourceMarkup(zero),/输入 0 \/ 输出 0/);
  assert.match(costSourceMarkup(zero),/\$0\.000000/);
  const partial={...zero,calls:2,cost:{...zero.cost,amount_usd:null,missing_calls:1}};
  assert.match(costSourceMarkup(partial),/输入 已知 0 \/ 输出 已知 0/);
  assert.match(costSourceMarkup(partial),/已知部分 \$0\.000000（未完整估算）/);
});

test('evidence list keeps unknown, partial and explicit zero separate',()=>{
  const html=costCoverageMarkup({evidence_totals:{
    subscription_reference:{known_reference_amount_usd:0,known_reference_amount_available:false,missing_calls:1},
    price_estimate:{known_amount_usd:.02,known_amount_available:true,missing_calls:1},
    local_no_api_fee:{known_amount_usd:0,known_amount_available:true,missing_calls:0}}});
  assert.match(html,/订阅 API 等价参考：未完整估算/);
  assert.match(html,/按用量与价格估算：已知部分 \$0\.020000（未完整估算）/);
  assert.match(html,/本地调用（API费用为零）：\$0\.000000/);
});

test('public rendering shows unknown total and unregistered expenses, while keeping explicit zero',()=>{
  const {document}=parseHTML('<div id="cost"></div>');
  const root=document.querySelector('#cost');
  const data={known_total_usd:0,known_total_available:false,non_model_amount_usd:0,non_model_amount_available:false,
    coverage_details:{calls:1,missing_price_or_usage_calls:1},sources:[source]};
  renderExperimentCosts(root,{run_id:'fixture',cost_attribution:data});
  assert.match(root.querySelector('.expense-total').textContent,/未完整估算 \/ 其中非模型开销 未登记/);
  assert.doesNotMatch(root.querySelector('.expense-total').textContent,/\$0\.000000/);
  renderExperimentCosts(root,{run_id:'fixture',cost_attribution:{...data,known_total_available:true,non_model_amount_available:true}});
  assert.match(root.querySelector('.expense-total').textContent,/已知部分.*\$0\.000000 \/ 其中非模型开销 \$0\.000000/);
});

const legacyLocal={phase:'agent',provider:'local',model:'fixture',calls:1,failed_calls:0,
  known_input_tokens:0,known_output_tokens:0,known_inference_s:0,
  cost:{amount_usd:0,known_amount_usd:0,reference_amount_usd:null,known_reference_amount_usd:0,
    billable_calls:0,reference_calls:0,local_calls:1,total_calls:1,priced_calls:1,missing_calls:0,
    evidence_totals:{local_no_api_fee:{known_amount_usd:0,known_reference_amount_usd:0}}}};

test('legacy explicit local zero uses complete amount and global complete usage evidence',()=>{
  const {document}=parseHTML('<div id="cost"></div>');const root=document.querySelector('#cost');
  renderExperimentCosts(root,{run_id:'legacy',cost_attribution:{known_total_usd:0,non_model_amount_usd:0,
    non_model_by_category:{},non_model_evidence_totals:{},sources:[legacyLocal],
    coverage_details:{calls:1,known_usage_calls:1,missing_price_or_usage_calls:0},
    evidence_totals:legacyLocal.cost.evidence_totals}});
  assert.match(root.querySelector('.expense-total').textContent,/合计 \$0\.000000/);
  assert.match(root.querySelector('.expense-total').textContent,/非模型开销 未登记/);
  assert.match(root.querySelector('.expense-sources').textContent,/输入 0 \/ 输出 0/);
  assert.match(root.querySelector('.expense-sources').textContent,/输入 1 \/ 1 次 \/ 输出 1 \/ 1 次/);
  assert.match(root.querySelector('.expense-coverage').textContent,/本地调用（API费用为零）：\$0\.000000/);
});

test('legacy accounted zero expense stays registered and unknown accumulator stays unknown',()=>{
  const {document}=parseHTML('<div id="cost"></div>');const root=document.querySelector('#cost');
  const data={known_total_usd:0,non_model_amount_usd:0,sources:[],coverage_details:{calls:1,missing_price_or_usage_calls:1},
    non_model_by_category:{compute:0},non_model_evidence_totals:{actual_invoice:0}};
  renderExperimentCosts(root,{run_id:'legacy',cost_attribution:data});
  assert.match(root.querySelector('.expense-total').textContent,/\$0\.000000 \/ 其中非模型开销 \$0\.000000/);
  renderExperimentCosts(root,{run_id:'legacy',cost_attribution:{...data,non_model_by_category:{},non_model_evidence_totals:{}}});
  assert.match(root.querySelector('.expense-total').textContent,/未完整估算 \/ 其中非模型开销 未登记/);
});

test('old zero usage with incomplete group coverage is unknown, and old partial evidence is labelled',()=>{
  const row={...legacyLocal,cost:{...legacyLocal.cost,amount_usd:null,missing_calls:1}};
  const html=costSourceMarkup(row);
  assert.match(html,/输入 未知（覆盖未记录） \/ 输出 未知（覆盖未记录）/);
  assert.match(html,/输入 未知 \/ 1 次/);
  assert.doesNotMatch(html,/输入 未返回/);
  const partial=costCoverageMarkup({evidence_totals:{price_estimate:{known_amount_usd:.0001}}});
  assert.match(partial,/已知部分 \$0\.000100（覆盖未知）/);
});

test('legacy measured zero plus unknown stays partial without treating excluded or ambiguous counts as evidence',()=>{
  for(const reference of [false,true]){
    const kind=reference?'subscription_reference':'price_estimate';
    const cost={...legacyLocal.cost,amount_usd:null,reference_amount_usd:null,total_calls:2,priced_calls:1,missing_calls:1,
      billable_calls:reference?0:2,local_calls:0,reference_calls:reference?2:0,has_reference:reference,
      evidence_totals:{[kind]:{known_amount_usd:0,known_reference_amount_usd:0}}};
    const row={...legacyLocal,calls:2,cost};
    assert.match(costSourceMarkup(row),/已知部分 \$0\.000000（未完整估算）/);
    assert.doesNotMatch(costSourceMarkup(row,false,1),/已知部分 \$0/);
    const html=costCoverageMarkup({sources:[row],coverage_details:{missing_price_or_usage_calls:1},evidence_totals:cost.evidence_totals});
    assert.match(html,/已知部分 \$0\.000000（未完整估算）/);
    assert.doesNotMatch(costSourceMarkup({...row,cost:{...cost,billable_calls:2,reference_calls:2,has_reference:true}}),/已知部分 \$0/);
  }
});
