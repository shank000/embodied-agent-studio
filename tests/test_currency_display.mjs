import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {formatCurrencyAmount,installCurrencyDisplay,referenceExchangeRate} from '../src/currency_display.js';

function setup(){
  const {document,window}=dom('<div data-currency-controls="results"></div><dl><div data-currency-host="lab"><dt>已知费用</dt><dd data-currency-amount="0.155828" data-currency-approx="true">≈ USD 0.155828</dd></div></dl><span id="missing">费用待确认</span>');
  const saved=new Map();window.localStorage={getItem:key=>saved.get(key)||null,setItem:(key,value)=>saved.set(key,value)};
  const dispose=installCurrencyDisplay(document),amount=document.querySelector('dd');
  const flush=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
  return{document,amount,saved,dispose,flush};
}
test('currency conversion keeps precise small amounts, explicit zero and missing costs distinct',()=>{
  assert.equal(formatCurrencyAmount(.155828,'USD'),'USD 0.155828');
  assert.equal(formatCurrencyAmount(.155828,'CNY',7),'≈ ¥ 1.090796');
  assert.equal(formatCurrencyAmount(0,'CNY',7),'≈ ¥ 0.00');
  for(const value of [null,undefined,NaN,'0',-1])assert.equal(formatCurrencyAmount(value,'CNY',7),'费用待确认');
  assert.equal(formatCurrencyAmount(1,'CNY',0),'费用待确认');
  assert.match(formatCurrencyAmount(1e-12,'CNY',7),/e-12/);
});
test('switching currency updates all annotated costs and controls, preserves the source value and follows live updates',async()=>{
  const {document,amount,saved,dispose,flush}=setup();
  document.querySelector('[data-currency=CNY]').click();await flush();
  assert.equal(amount.textContent,formatCurrencyAmount(.155828,'CNY',referenceExchangeRate.rate));
  assert.equal(amount.dataset.currencyAmount,'0.155828');assert.equal(amount.title,'人民币估算');
  assert.equal(document.querySelectorAll('[data-currency=CNY][aria-pressed=true]').length,2);
  amount.dataset.currencyAmount='0.2';amount.textContent='USD 0.2';await flush();
  assert.equal(amount.textContent,formatCurrencyAmount(.2,'CNY',referenceExchangeRate.rate));
  assert.equal(document.getElementById('missing').textContent,'费用待确认');assert.equal(saved.size,1);
  document.querySelector('[data-currency=USD]').click();await flush();assert.equal(amount.textContent,'≈ USD 0.20');
  dispose();
});
test('currency controls expose only two currencies and restore a saved selection without a rate panel',async()=>{
  const {document,amount,dispose,flush}=setup();document.querySelector('[data-currency=CNY]').click();await flush();
  assert.equal(document.querySelectorAll('.currency-control button').length,4);
  assert.equal(document.querySelector('.currency-rate'),null);
  assert.doesNotMatch(document.body.textContent,/汇率/);
  dispose();const stop=installCurrencyDisplay(document);await flush();
  assert.equal(document.querySelector('[data-currency=CNY]').getAttribute('aria-pressed'),'true');
  assert.equal(amount.title,'人民币估算');stop();
});
