import test from 'node:test';
import assert from 'node:assert/strict';
import {dom} from './dom_fixture.mjs';
import {parseSeedList,createEvaluationSetup} from '../src/lab_evaluation_setup.js';
const fixture=()=>dom(`<form><fieldset class="lab-methods"><legend>方法</legend><div id="lab-method-list">${['A','B','C'].map((name,i)=>`<article><label><input type="checkbox" name="method_ids" value="m${i}"><strong>${name}</strong></label></article>`).join('')}</div></fieldset><div class="lab-environment-fields"><label><span id="lab-seed-label">种子</span><input name="seeds" value="42"></label></div><div class="lab-plan-actions"><button id="lab-generate-plan">生成</button></div></form>`);

test('seed parsing handles pasted lists and rejects ambiguous/numeric duplicate input',()=>{
 assert.deepEqual(parseSeedList('42，43 44\n45;46'),[42,43,44,45,46]);
 assert.deepEqual(parseSeedList('0,4294967295'),[0,4294967295]);
 for(const value of ['','1,','1,,2','1,01','1.1','-1','1e3','4294967296',Array.from({length:21},(_,i)=>i).join(',')])assert.throws(()=>parseSeedList(value),value);
});

test('selection order survives refresh/reordering, and single mode keeps the queue head',()=>{
 const {document}=fixture(),form=document.querySelector('form');let setup;
 setup=createEvaluationSetup({form,onChange:()=>setup.refresh({tasks:4,totalTasks:6})});
 const inputs=[...form.querySelectorAll('[name=method_ids]')];inputs[1].checked=true;setup.refresh({tasks:4});
 form.querySelector('.lab-eval-segments button:last-child').click();inputs[0].checked=true;inputs[2].checked=true;
 setup.refresh({tasks:4});assert.deepEqual(setup.methodIds(),['m1','m0','m2']);
 form.querySelector('[data-move-id=m2][data-delta="-1"]').click();assert.deepEqual(setup.methodIds(),['m1','m2','m0']);
 // A method-list API refresh changes DOM order, not the chosen execution queue.
 const list=form.querySelector('#lab-method-list');list.prepend(inputs[2].closest('article'));setup.refresh({tasks:4});assert.deepEqual(setup.methodIds(),['m1','m2','m0']);
 form.querySelector('.lab-eval-segments button:first-child').click();assert.deepEqual(setup.methodIds(),['m1']);
 assert.equal(form.querySelector('.lab-method-queue').hidden,true);
});

test('seeds, live matrix and invalid inputs control plan generation together',()=>{
 const {document}=fixture(),form=document.querySelector('form');let setup;
 setup=createEvaluationSetup({form,onChange:()=>setup.refresh({tasks:54})});
 const inputs=[...form.querySelectorAll('[name=method_ids]')];inputs[0].checked=true;inputs[1].checked=true;
 setup.refresh({tasks:54});form.querySelector('.lab-seed-presets button:nth-child(2)').click();
 assert.deepEqual(setup.refresh({tasks:54}),{methodIds:['m0','m1'],seeds:[42,43,44],total:324,valid:true});
 assert.equal(form.querySelectorAll('.lab-seed-chips span').length,3);
 const seed=form.querySelector('[name=seeds]');seed.value='42,042';setup.refresh({tasks:54});
 assert.equal(form.querySelector('#lab-generate-plan').disabled,true);assert.match(form.querySelector('#lab-seed-feedback').textContent,/重复/);
 seed.value=Array.from({length:20},(_,i)=>i).join(',');setup.refresh({tasks:2000});assert.equal(form.querySelector('#lab-generate-plan').disabled,true);
});
