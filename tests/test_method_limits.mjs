import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {createMethodLimits,checkedLimit,checkedReasoning} from '../src/method_limits.js';

test('method editing changes the draft only and preserves per-model limits',()=>{
 const {document,Event}=dom();globalThis.document=document;
 const recipe={agent:{harness_mode:'autonomous',timeout_s:120,autonomy_timeout_s:3600,
  router:{enabled:true,targets:[{id:'a',model:'Qwen',timeout_s:120,max_output_tokens:4096,weight:1},
   {id:'b',model:'DeepSeek',timeout_s:90,max_output_tokens:8192,weight:0}]}},other:'preserved'};
 const original=JSON.stringify(recipe);let changed;
 const editor=createMethodLimits(recipe,{editable:true,onChange:value=>{changed=value;}});
 for(const input of editor.root.querySelectorAll('input'))input.setCustomValidity=()=>{};
 const timeout=editor.root.querySelector('[data-limit=timeout_s]');timeout.value='600';timeout.dispatchEvent(new Event('input'));
 assert.equal(changed.agent.router.targets[0].timeout_s,600);
 assert.equal(changed.agent.router.targets[1].timeout_s,90);
 assert.equal(changed.agent.timeout_s,120);assert.equal(changed.other,'preserved');
 assert.equal(JSON.stringify(recipe),original);assert.match(editor.root.textContent,/任务总时限/);
 timeout.value='601';assert.throws(()=>editor.read(),/单次模型请求/);
});

test('read-only view exposes request and session scopes without JSON or credentials',()=>{
 globalThis.document=dom().document;
 const view=createMethodLimits({agent:{model:'Qwen',harness_mode:'autonomous',timeout_s:300,autonomy_timeout_s:3600,max_output_tokens:16384}});
 assert.equal(view.root.querySelectorAll('input').length,0);
 assert.match(view.root.textContent,/300/);assert.match(view.root.textContent,/工作台自主会话/);
 for(const bad of ['',0,-1,601,'NaN',1.5])assert.throws(()=>checkedLimit('timeout_s',bad));
 assert.equal(checkedLimit('timeout_s','600'),600);
});

test('explicit effort and output budget survive editing without changing the original recipe',()=>{
 globalThis.document=dom().document;
 const recipe={agent:{provider:'compatible',reasoning:null,reasoning_native:false,timeout_s:600,max_output_tokens:65536}};
 const editor=createMethodLimits(recipe,{editable:true});
 editor.root.querySelector('[data-limit=reasoning]').value='xhigh';
 const saved=editor.read();assert.equal(saved.agent.reasoning,'xhigh');assert.equal(saved.agent.reasoning_native,true);
 assert.equal(saved.agent.max_output_tokens,65536);assert.equal(recipe.agent.reasoning,null);
 for(const value of ['<high>','a b','x'.repeat(65)])assert.throws(()=>checkedReasoning(value));
 assert.equal(checkedReasoning('  '),null);
});
test('native Codex output cap is identified as service-managed rather than editable',()=>{
 globalThis.document=dom().document;
 const view=createMethodLimits({agent:{provider:'codex',model:'gpt-6-astra',reasoning:'medium',timeout_s:600,max_output_tokens:16384}},{editable:true});
 assert.equal(view.root.querySelector('[data-limit=max_output_tokens]'),null);
 assert.match(view.root.textContent,/原生服务/);assert.equal(view.read().agent.max_output_tokens,16384);
});
