import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {renderLabJobCard} from '../src/job_card.js';
import {installInterfaceMotion} from '../src/interface_motion.js';
test('job cards retain status icon, focusable button and progress nodes through polls, and stop on completion',()=>{
  const {document}=dom('<button></button>'),button=document.querySelector('button'),job={id:'a',status:'running',kind:'evaluation',created_at:'2026-11-15T04:33:00',aggregate:{planned:54,statuses:{completed:2,running:1}}};
  renderLabJobCard(button,job,'运行中','任务评测');const icon=button.querySelector('i'),bar=button.querySelector('.record-progress>span');
  assert.equal(button.dataset.state,'running');assert.match(button.textContent,/已处理 2 \/ 54/);
  renderLabJobCard(button,{...job,aggregate:{planned:54,statuses:{completed:3,running:1}}},'运行中','任务评测');
  assert.equal(button.querySelector('i'),icon);assert.equal(button.querySelector('.record-progress>span'),bar);assert.ok(Math.abs(parseFloat(bar.style.width)-3/54*100)<1e-6);
  renderLabJobCard(button,{...job,status:'completed'},'已结束','任务评测');assert.equal(button.dataset.state,'completed');
  renderLabJobCard(button,{...job,aggregate:null},'运行中','任务评测');assert.equal(button.querySelector('.record-progress').hidden,true);
});
test('decorative motion pauses in background tabs and resumes with visibility',()=>{
  const {document,window}=dom();let hidden=false;Object.defineProperty(document,'hidden',{configurable:true,get:()=>hidden});
  const dispose=installInterfaceMotion(document);assert.equal(document.body.classList.contains('motion-suspended'),false);
  hidden=true;document.dispatchEvent(new window.Event('visibilitychange'));assert.equal(document.body.classList.contains('motion-suspended'),true);
  hidden=false;document.dispatchEvent(new window.Event('visibilitychange'));assert.equal(document.body.classList.contains('motion-suspended'),false);dispose();
});
