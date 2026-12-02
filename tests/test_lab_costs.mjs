import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {callCostSummary,publishLabCosts,renderAttemptCost} from '../src/lab_costs.js';
import {createLabMonitor} from '../src/lab_monitor.js';
import {installCurrencyDisplay,formatCurrencyAmount} from '../src/currency_display.js';
const paid=(id,amount)=>({call_id:id,status:'complete',cost:{known_amount_available:true,known_amount_usd:amount}});
test('costs deduplicate within each run, exclude included calls and keep unknown, zero and subscription reference distinct',()=>{
  const calls=[paid('a',.1),paid('a',.1),{...paid('a',.2),run_id:'other'},paid('zero',0),{...paid('child',20),billing_scope:'included'},
    {call_id:'running',status:'running'},{call_id:'missing',status:'complete'},
    {call_id:'subscription',cost:{has_reference:true,known_reference_amount_available:true,known_reference_amount_usd:4}}];
  const summary=callCostSummary({session_calls:calls});assert.ok(Math.abs(summary.amount-.3)<1e-10);
  assert.equal(summary.priced,3);assert.equal(summary.pending,1);assert.equal(summary.missing,1);assert.equal(summary.referenceAmount,4);
  assert.equal(callCostSummary({session_calls:[{call_id:'unknown',cost:{known_amount_available:true}}]}).priced,0);
});
test('attempt cost never borrows a previous run or job and shows unavailable costs without a false zero',()=>{
  const {document}=dom(),host=document.querySelector('main'),snapshot={jobId:'job-a',runs:{a:{summary:callCostSummary({session_calls:[paid('p',.4)]})}}};
  renderAttemptCost(host,{jobId:'job-a',attempt:{run_id:'a'},snapshot});assert.equal(host.querySelector('[data-currency-amount]').dataset.currencyAmount,'0.4');
  renderAttemptCost(host,{jobId:'job-a',attempt:{run_id:'b'},snapshot});assert.equal(host.querySelector('[data-currency-amount]'),null);assert.match(host.textContent,/等待调用记录/);
  renderAttemptCost(host,{jobId:'job-b',attempt:{run_id:'a'},snapshot});assert.equal(host.querySelector('[data-currency-amount]'),null);
  renderAttemptCost(host,{jobId:'job-a',attempt:{run_id:'a'},snapshot:{jobId:'job-a',runs:{a:{error:'failed'}}}});assert.match(host.textContent,/费用暂不可用/);
});
test('current and inspected task amounts update independently and follow the shared currency',async()=>{
  const {document,window}=dom('<main><div id="lab-job-summary"></div></main>'),view=createLabMonitor(document.querySelector('main'));
  window.localStorage={getItem:()=>null,setItem(){}};const stop=installCurrencyDisplay(document);
  const job={id:'job',kind:'evaluation',status:'running',attempts:[{name:'任务 A',run_id:'a',status:'completed'},{name:'任务 B',run_id:'b',status:'running'}]};
  view.update(job);publishLabCosts(document,{jobId:'job',runs:{a:{summary:callCostSummary({session_calls:[paid('a',.1)]})},b:{summary:callCostSummary({session_calls:[paid('b',.2)]})}}});
  view.root.querySelector('[data-inspect="0"]').click();await new Promise(resolve=>setTimeout(resolve,0));
  document.querySelector('[data-currency=CNY]').click();await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(view.root.querySelector('.monitor-current .attempt-cost-value').textContent,formatCurrencyAmount(.2,'CNY'));
  assert.equal(view.root.querySelector('.monitor-inspector .attempt-cost-value').textContent,formatCurrencyAmount(.1,'CNY'));
  const current=view.root.querySelector('.monitor-current .attempt-cost');
  view.update({...job,attempts:[job.attempts[0],{name:'任务 C',run_id:'c',status:'running'}]});await new Promise(resolve=>setTimeout(resolve,0));
  assert.match(current.textContent,/等待调用记录/);assert.equal(current.querySelector('[data-currency-amount]'),null);
  stop();view.destroy();
});
