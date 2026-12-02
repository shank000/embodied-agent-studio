import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {installProductCopy,productText} from '../web/login/product-copy.js';
import {installInformationDesign} from '../src/information_design.js';

test('interface language is shorter and consistent without changing units or scientific conclusions',()=>{
  assert.equal(productText('实验编排 / RSI 实验室'),'实验编排');
  assert.equal(productText('保存不可变版本'),'保存方法版本');
  assert.equal(productText('开始配对评测'),'开始同条件评测');
  assert.equal(productText('本工作区实测'),'评测记录');
  assert.equal(productText('成功率 25% / 4 个种子 / 耗时 35.2 s'),'成功率 25% / 4 个种子 / 耗时 35.2 s');
});

test('raw model output, task instructions, names, consent and field values survive global copy updates',()=>{
  const text='保存不可变版本 HTTP 429 SHA-256 '+ 'a'.repeat(64);
  const {document}=dom(`<button>保存不可变版本</button><pre>${text}</pre><p id="result-task-text">${text}</p><p class="run-task-summary">${text}</p><input value="${text}"><textarea>${text}</textarea><button class="run-list-item"><strong>保存不可变版本</strong></button><label><input id="hp-consent" type="checkbox">允许在本机执行本次检索或生成的 Python 程序（拥有本机用户权限），并保存通过验证的版本。</label>`);
  const stop=installProductCopy(document);
  assert.equal(document.querySelector('button').textContent,'保存方法版本');
  for(const selector of ['pre','#result-task-text','.run-task-summary','textarea'])assert.equal(document.querySelector(selector).textContent,text);
  assert.equal(document.querySelector('input').value,text);assert.equal(document.querySelector('.run-list-item strong').textContent,'保存不可变版本');
  assert.match(document.getElementById('hp-consent').parentElement.textContent,/拥有本机用户权限/);stop();
});

test('secondary explanations fold without cloning their content or hiding live status and warnings',async()=>{
  const explanation='每轮发送同一物理时刻的原生相机图像与机械臂状态。相机名称保留所属位置，画面在下一轮观察时更新，记录随实验保存。';
  const {document}=dom(`<section><p id="camera-description">${explanation}</p><p id="agent-contract-text" role="status">${explanation}</p><p class="config-error">请先连接模型</p><p id="result-task-text">${explanation}</p></section>`);
  const original=document.getElementById('camera-description'),stop=installInformationDesign(document);
  const fold=original.parentElement;assert.equal(fold.tagName,'DETAILS');assert.equal(fold.hasAttribute('open'),false);
  assert.equal(original.textContent,explanation);assert.equal(document.getElementById('camera-description'),original);
  assert.equal(document.getElementById('agent-contract-text').closest('details'),null);
  assert.equal(document.getElementById('result-task-text').closest('details'),null);
  assert.equal(document.querySelector('.config-error').hidden,false);
  original.hidden=true;await new Promise(resolve=>setTimeout(resolve,0));assert.equal(fold.hidden,true);
  original.hidden=false;await new Promise(resolve=>setTimeout(resolve,0));assert.equal(fold.hidden,false);
  assert.equal(document.querySelectorAll('.context-explanation').length,1);stop();
});

test('late-loading explanations are enhanced once and short descriptions stay inline',async()=>{
  const {document}=dom('<section></section>'),stop=installInformationDesign(document);
  document.querySelector('section').innerHTML='<p id="rsi-agent-provider-help">可沿用工作台模型</p>';
  await new Promise(resolve=>setTimeout(resolve,0));const p=document.getElementById('rsi-agent-provider-help');assert.equal(p.closest('details'),null);
  p.textContent='说明内容用于解释模型接口的连接方式和版本保存规则。'.repeat(4);
  await new Promise(resolve=>setTimeout(resolve,0));assert.equal(p.closest('details').className,'context-explanation');stop();
});
