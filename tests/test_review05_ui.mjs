// Real DOM/event contracts with isolated HTTP fixtures, not browser acceptance.
import test from 'node:test';import assert from 'node:assert/strict';import fs from 'node:fs';import vm from 'node:vm';import postcss from 'postcss';
import {dom} from './dom_fixture.mjs';
import {createRouterEditor,routerPreset} from '../src/model_router.js';
import {recordDisplayName} from '../web/portal/record_display.js';

test('Router disclosure preserves all values, weights and key semantics; invalid hidden fields reveal their own group',()=>{
 const {document,Event}=dom('<form><main></main></form>'),root=document.querySelector('main'),editor=createRouterEditor(root);
 editor.load({...routerPreset(),enabled:true});
 const cards=[...root.querySelectorAll('.router-targets > .router-target')],first=cards[0];assert.equal(cards.length,2);
 assert.equal(first.querySelector('[data-field=model]').closest('details'),null);
 assert.equal(first.querySelector('[data-field=weight]').closest('details'),null);
 for(const card of cards){assert.equal(card.querySelector('.router-connection').hasAttribute('open'),false);assert.equal(card.querySelector('.router-advanced').hasAttribute('open'),false);}
 first.querySelector('[data-field=base_url]').value='https://endpoint.example/v1';first.querySelector('[data-field=api_key]').value='private-test-key';
 first.querySelector('[data-field=weight]').value='3';cards[1].querySelector('[data-field=weight]').value='7';root.dispatchEvent(new Event('input'));
 assert.equal(first.querySelector('.router-target-probability').textContent,'概率 30.00%');
 assert.match(first.querySelector('.router-target-connection').textContent,/访问未验证/);
 assert.doesNotMatch(root.textContent,/private-test-key/);
 const before=JSON.stringify(editor.read());for(const detail of root.querySelectorAll('details')){detail.open=true;detail.open=false;}
 assert.equal(JSON.stringify(editor.read()),before,'closing groups cannot disable or discard configuration');
 const timeout=first.querySelector('[data-field=timeout_s]');timeout.dispatchEvent(new Event('invalid',{bubbles:true}));
 assert.equal(first.querySelector('.router-advanced').open,true);
 assert.equal(first.querySelector('.router-connection').open,false);
 assert.equal(timeout.closest('form'),document.querySelector('form'));
 root.querySelector('[data-router=enabled]').checked=false;root.dispatchEvent(new Event('change'));
 assert.equal(editor.read().enabled,false);root.querySelector('[data-router=enabled]').checked=true;root.dispatchEvent(new Event('change'));
 assert.equal(JSON.stringify(editor.read()),before);
});

function account(fetch){
 const {document,Event}=dom(fs.readFileSync('web/portal/account.html','utf8').match(/<body[^>]*>([\s\S]*)<\/body>/)[1]);document.body.dataset.portal='account';
 const context=vm.createContext({AbortSignal,document,recordDisplayName,createPresenceTab:()=>({id:'test-tab'}),window:{location:{assign(){}}},fetch,setInterval(){}});
 const source=fs.readFileSync('web/portal/portal.js','utf8').replace(/^import .*;$/gm,'');vm.runInContext(source.slice(0,source.indexOf('session().then(refresh)')),context);
 return {document,Event,load:()=>vm.runInContext('account()',context)};
}
test('account overview uses confirmed server names and keeps failed edits, role and request contract intact',async()=>{
 const calls=[];let failure=false;
 const ui=account(async(url,options)=>{
  calls.push({url,options});if(url==='/api/session')return {ok:true,status:200,json:async()=>({name:'原始 · 名称',role:'guest',workspace:{status:'ready'},expires_at:'2026-11-15T23:59:00Z'})};
  if(url==='/api/runs?limit=12')return {ok:true,status:200,json:async()=>[]};
  assert.equal(url,'/api/session/name');return {ok:!failure,status:failure?400:200,json:async()=>failure?{detail:'真实名称错误'}:{name:'服务器确认名称'}};
 });
 await ui.load();const doc=ui.document,input=doc.querySelector('#workspace-name'),form=doc.querySelector('#workspace-name-form');
 assert.equal(doc.querySelector('#workspace-title').textContent,'原始 · 名称');assert.equal(doc.querySelector('#workspace-status').textContent,'就绪');
 assert.equal(form.closest('details').hasAttribute('open'),false);assert.match(doc.querySelector('#records').textContent,/完成实验后在这里查看记录/);
 input.value=' 候选名称 ';form.dispatchEvent(new ui.Event('submit',{cancelable:true}));await new Promise(r=>setImmediate(r));
 assert.equal(doc.querySelector('#workspace-title').textContent,'服务器确认名称');assert.equal(input.value,'服务器确认名称');
 const request=calls.find(c=>c.url==='/api/session/name');assert.equal(request.options.credentials,'same-origin');assert.deepEqual(JSON.parse(request.options.body),{name:'候选名称'});
 failure=true;input.value='保留未保存的输入';form.dispatchEvent(new ui.Event('submit',{cancelable:true}));await new Promise(r=>setImmediate(r));
 assert.equal(doc.querySelector('#workspace-title').textContent,'服务器确认名称');assert.equal(input.value,'保留未保存的输入');assert.equal(doc.querySelector('#page-message').textContent,'真实名称错误');
 assert.equal(doc.querySelector('#account-role').textContent,'游客');assert.match(doc.querySelector('#recovery-note').textContent,/Cookie/);
});

test('result list, selection label and detail names normalize only the generated separator',()=>{
 const {document}=dom('<div id="run-list"></div><p id="results-count"></p>');
 const generated='vendor/model·variant · 2026-11-05 13:55:03',custom='自己的 · 计划';
 const records=[{run_id:'a',default_name:generated,display_name:generated,status:'completed',kind:'agent'},{run_id:'b',default_name:generated,display_name:custom,custom_name:custom,status:'error',kind:'agent'}];
 const before=JSON.stringify(records),source=fs.readFileSync('src/research.js','utf8');
 const context=vm.createContext({AbortSignal,document,$:s=>document.querySelector(s),recordDisplayName,runs:records,checkedResults:new Set(),selectedRun:null,resultMutationPending:false,filteredResults:()=>records,resultScope:()=>false,renderBatchControls(){},runKinds:x=>x,statuses:{},metric:x=>x,secondsText:()=> '未记录',escape:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),showRun(){}});
 vm.runInContext(source.slice(source.indexOf('function resultName('),source.indexOf('function resultScope('))+source.slice(source.indexOf('function renderRunList('),source.indexOf('function renderBatchControls(')),context);
 vm.runInContext('renderRunList()',context);
 const rows=document.querySelectorAll('.run-select-row');assert.equal(rows[0].querySelector('strong').textContent,'vendor/model·variant / 2026-11-05 13:55:03');
 assert.equal(rows[0].querySelector('input').getAttribute('aria-label'),'选择实验 vendor/model·variant / 2026-11-05 13:55:03');assert.equal(rows[1].querySelector('strong').textContent,custom);
 assert.equal(vm.runInContext('resultName(runs[0])',context),rows[0].querySelector('strong').textContent);
 assert.equal(JSON.stringify(records),before);
});

test('legacy responsive viewport dimensions cannot override the desktop frame through important declarations',()=>{
 const violations=[];for(const file of ['src/research.css','src/style.css','src/studio.css','src/tieract.css'])postcss.parse(fs.readFileSync(file,'utf8')).walkRules(rule=>{
  if(!rule.selectors.some(s=>s==='.native-viewport'||s.endsWith(' #viewport')))return;
  rule.walkDecls(/^(height|min-height|aspect-ratio)$/,d=>{if(d.important)violations.push({file,selector:rule.selector,property:d.prop});});
 });assert.deepEqual(violations,[]);
 const css=postcss.parse(fs.readFileSync('src/research.css','utf8'));const base=css.nodes.find(r=>r.type==='rule'&&r.selector==='.native-viewport');assert.equal(base.nodes.find(d=>d.prop==='min-height').value,'420px','04a default remains intact');
});
