import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import postcss from 'postcss';
import {dom} from './dom_fixture.mjs';
import {installSurfaceLayout} from '../src/surface_layout.js';

test('policy dialog keeps original controls, values and submit handlers while isolating its scroll area',()=>{
 const html=readFileSync(new URL('../index.html',import.meta.url),'utf8');const {document,Event}=dom(html.match(/<body[^>]*>([\s\S]*?)<\/body>/i)[1]);
 const form=document.getElementById('policy-config-form'),controls=[...form.querySelectorAll('input,select,button')],error=document.getElementById('policy-config-error');let submits=0;
 form.addEventListener('submit',event=>{event.preventDefault();submits++;});controls[0].value='saved-model';
 installSurfaceLayout(document);installSurfaceLayout(document);
 assert.equal(form.children.length,2);assert.equal(error.parentElement.className,'surface-dialog-actions');
 assert.equal(document.getElementById('close-policy-config').closest('header').className,'surface-dialog-header');
 for(const control of controls)assert.ok(form.contains(control));assert.equal(controls[0].value,'saved-model');
 form.dispatchEvent(new Event('submit',{cancelable:true}));assert.equal(submits,1);
});

test('layout overrides are valid CSS and cover the actual high-specificity lab button and modal rules',()=>{
 for(const name of ['model_setup','trace_layout','selection_ui','surface_layout','research_layout'])assert.doesNotThrow(()=>postcss.parse(readFileSync(new URL(`../src/${name}.css`,import.meta.url),'utf8')));
 const css=postcss.parse(readFileSync(new URL('../src/trace_layout.css',import.meta.url),'utf8'));
 const block=css.nodes.find(node=>node.type==='rule'&&node.selectors?.includes('body.studio-ui #lab-view .execution-trace button.trace-block'));
 const declarations=Object.fromEntries(block.nodes.filter(node=>node.type==='decl').map(node=>[node.prop,node.value]));
 assert.equal(declarations['min-height'],'0');assert.equal(declarations.padding,'0');assert.equal(declarations.position,'absolute');assert.equal(declarations['box-sizing'],'border-box');
 const model=readFileSync(new URL('../src/model_setup.css',import.meta.url),'utf8');
 assert.match(model,/\.tieract-config-fields\{[^}]*padding:20px var\(--config-inset\)/);
 assert.match(model,/\.tieract-config-actions\{[^}]*padding:14px var\(--config-inset\)/);
});

test('workspace actions join the context toolbar without recreating controls or handlers',()=>{
 const {document}=dom('<main><div class="shell-page-actions"><div class="layout-toolbar"><button id="layout">布局</button></div><button id="reset">重置</button></div><section><div class="tieract-context-line"><dl>环境与任务</dl><button id="studio-resources">配置环境</button></div></section></main>');
 const actions=document.querySelector('.shell-page-actions'),reset=document.getElementById('reset');let calls=0;reset.addEventListener('click',()=>calls++);
 installSurfaceLayout(document);installSurfaceLayout(document);
 assert.equal(actions.closest('.tieract-context-line'),document.querySelector('.tieract-context-line'));assert.equal(document.querySelectorAll('.workspace-context-actions').length,1);assert.equal(reset,document.getElementById('reset'));reset.click();assert.equal(calls,1);
});
