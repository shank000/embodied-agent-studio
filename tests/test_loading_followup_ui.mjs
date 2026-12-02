import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {dom} from './dom_fixture.mjs';
const strip=s=>s.replace(/^(?:import\b.*|export\s+\{[^}]*\}\s+from\s+['"][^'"]+['"]);\s*$/gm,'').replace(/\bexport /g,'');
const flush=async()=>{for(let i=0;i<40;i++)await Promise.resolve();};
const defer=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
function skillsFixture(respond,{legacy=false}={}){
 const {document,window,Event}=dom(readFileSync('web/portal/skills.html','utf8')),calls=[];
 if(legacy){document.querySelector('#skills-read-status').remove();document.querySelector('#skills-retry').remove();}
 const scope=vm.createContext({document,window,Event,URLSearchParams,location:{assign(){}},setInterval(){},
  createPresenceTab:()=>({id:'test-tab'}),fetch:async(url,options)=>{
   calls.push({url,options});const data=url==='/api/presence'?{}:await respond(url,options);
   return {ok:true,status:200,json:async()=>data};
  }});
 vm.runInContext(strip(readFileSync('web/portal/community_ui.js','utf8'))+'\n'+strip(readFileSync('web/portal/skills.js','utf8')),scope);
 return {document,scope,calls,click:s=>document.querySelector(s).click()};
}
test('skills initial request is indeterminate then preserves genuine empty state',async()=>{
 const gate=defer(),ui=skillsFixture(()=>gate.promise),status=ui.document.querySelector('#skills-read-status');
 assert.match(status.textContent,/正在读取/);assert.equal(status.querySelector('progress').hasAttribute('value'),false);
 assert.equal(ui.document.querySelector('#skills-list').getAttribute('aria-busy'),'true');
 assert.equal(ui.document.querySelector('#skill-next').disabled,true);
 gate.resolve({items:[],total:0});await flush();
 assert.equal(status.hidden,true);assert.match(ui.document.querySelector('#skills-list').textContent,/暂无共享技能/);
 assert.equal(ui.document.querySelector('#skills-list').getAttribute('aria-busy'),'false');
 assert.equal(ui.document.querySelector('#skill-count').textContent,'0 项');
});
test('skills errors and aborts are local, clean busy state and allow only explicit read retry',async()=>{
 for(const name of ['Error','AbortError']){
  let fail=true;const ui=skillsFixture(async()=>{if(fail)throw Object.assign(Error('fixture failure'),{name});return {items:[],total:0};});
  await flush();assert.equal(ui.document.querySelector('#skills-retry').hidden,false);
  assert.match(ui.document.querySelector('#skills-read-status').textContent,name==='AbortError'?/已取消/:/失败/);
  assert.equal(ui.document.querySelector('#skills-list').getAttribute('aria-busy'),'false');
  assert.equal(ui.calls.filter(x=>x.url.startsWith('/api/skills')).length,1);
  fail=false;ui.click('#skills-retry');await flush();
  assert.equal(ui.document.querySelector('#skills-retry').hidden,true);
  assert.equal(ui.document.querySelector('#community-message').textContent,'');
  assert.equal(ui.calls.filter(x=>x.url.startsWith('/api/skills')).length,2);
 }
});
test('skills rapid view changes ignore stale errors and show filtered empty state',async()=>{
 const pending=[],ui=skillsFixture(()=>{const gate=defer();pending.push(gate);return gate.promise;});
 ui.document.querySelector('#skill-query').value='test query';ui.click('[data-view=mine]');
 pending[1].resolve({items:[],total:0});await flush();pending[0].reject(Error('stale'));await flush();
 assert.match(ui.document.querySelector('#skills-list').textContent,/没有符合当前筛选/);
 assert.equal(ui.document.querySelector('#skills-read-status').hidden,true);
 assert.equal(ui.document.querySelector('#community-message').textContent,'');
 assert.equal(ui.document.querySelector('[data-view=mine]').getAttribute('aria-selected'),'true');
});
function analysisFixture(respond){
 const {document,window}=dom(readFileSync('index.html','utf8')),calls=[];
 const scope=vm.createContext({document,window,URLSearchParams,console,fetch:async url=>{calls.push(url);return {ok:true,json:async()=>await respond(url)};}});
 vm.runInContext(strip(readFileSync('src/research.js','utf8'))+";context={toast(){}};",scope);
 return {document,calls,run:code=>vm.runInContext(code,scope)};
}
const group={engine_id:'mujoco',engine_version:'test',evaluator_source:'native',evaluator_version:'test',robot:'panda',scene_id:'s',task_id:'t',harness:'workbench',model:'fixture-model',task:'fixture-task'};
test('analysis choices distinguish initial, pending and loaded without premature model prompts',async()=>{
 const gate=defer(),ui=analysisFixture(()=>gate.promise);ui.run('renderAnalysisCatalogStatus()');
 assert.match(ui.document.querySelector('#analysis-model').textContent,/尚未读取/);assert.equal(ui.calls.length,0);
 const pending=ui.run('refreshAnalysisCatalog()');
 assert.match(ui.document.querySelector('#analysis-model').textContent,/正在读取/);
 assert.match(ui.document.querySelector('#analysis-catalog-status').textContent,/完成时间未知/);
 assert.equal(ui.document.querySelector('#refresh-analysis').disabled,true);
 await ui.run('runAnalysis()');assert.equal(ui.calls.length,1);
 gate.resolve({groups:[group]});await pending;
 assert.equal(ui.document.querySelector('#analysis-model').disabled,false);
 assert.equal(ui.document.querySelector('#analysis-model').getAttribute('aria-busy'),'false');
 assert.match(ui.document.querySelector('#analysis-model').textContent,/fixture-model/);
 assert.equal(ui.document.querySelector('#analysis-catalog-status').hidden,true);
 assert.equal(ui.document.querySelector('#results-analysis-panel').hidden,true);
});
test('analysis error retry is read-only, and successful empty response is not an unresolved load',async()=>{
 let fail=true;const ui=analysisFixture(async()=>{if(fail)throw Error('catalog fixture failure');return {groups:[]};});
 await ui.run('refreshAnalysisCatalog()');
 assert.match(ui.document.querySelector('#analysis-model').textContent,/读取失败/);
 assert.equal(ui.document.querySelector('#analysis-model').disabled,true);
 assert.equal(ui.document.querySelector('#refresh-analysis').disabled,false);
 assert.equal(ui.document.querySelector('#refresh-analysis').textContent,'重试读取选项');
 assert.equal(ui.calls.length,1);fail=false;await ui.run('runAnalysis()');
 assert.equal(ui.calls.length,2);assert.match(ui.document.querySelector('#analysis-catalog-status').textContent,/暂无/);
 assert.match(ui.document.querySelector('#analysis-model').textContent,/暂无/);
 assert.equal(ui.document.querySelector('#results-error').hidden,true);
 assert.equal(ui.document.querySelector('#analysis-model').getAttribute('aria-busy'),'false');
});
test('older analysis response cannot clear newer request feedback or replace its choices',async()=>{
 const pending=[],ui=analysisFixture(()=>{const gate=defer();pending.push(gate);return gate.promise;});
 const first=ui.run('refreshAnalysisCatalog()'),second=ui.run('refreshAnalysisCatalog()');await flush();
 pending[0].resolve({groups:[]});await first;
 assert.equal(ui.document.querySelector('#analysis-model').getAttribute('aria-busy'),'true');
 pending[1].resolve({groups:[group]});await second;
 assert.match(ui.document.querySelector('#analysis-model').textContent,/fixture-model/);
 assert.equal(ui.document.querySelector('#analysis-catalog-status').hidden,true);
});

test('camera thumbnail disabled reasons track missing, loading, failed and ready images',()=>{
 const {document,window}=dom('<section id="camera-panel"><div class="camera-grid"><figure><div><img data-camera="front" hidden></div><figcaption><span>前方</span></figcaption></figure></div></section><span id="observation-time">尚未采集</span><button id="agent-stop" disabled>停止</button><button id="policy-stop" disabled>停止</button>');
 const callbacks=[],scope=vm.createContext({document,window,MutationObserver:class{constructor(fn){callbacks.push(fn);}observe(){}},ResizeObserver:class{observe(){}}});
 const img=document.querySelector('img');img.complete=false;img.naturalWidth=0;img.naturalHeight=0;
 vm.runInContext(strip(readFileSync('src/camera_viewer.js','utf8'))+';initCameraViewer();',scope);
 const box=img.parentElement;
 assert.equal(box.getAttribute('aria-disabled'),'true');assert.match(box.getAttribute('aria-label'),/尚未取得/);
 assert.match(box.querySelector('.camera-open-hint').textContent,/暂不能放大/);
 img.hidden=false;img.setAttribute('src','/fixture');callbacks[0]();assert.match(box.title,/图像加载中/);
 img.complete=true;callbacks[0]();assert.match(box.getAttribute('aria-label'),/图像不可用/);
 img.naturalWidth=640;img.naturalHeight=480;callbacks[0]();assert.equal(box.getAttribute('aria-disabled'),'false');
 assert.equal(box.getAttribute('aria-label'),'放大查看前方');assert.equal(box.getAttribute('tabindex'),'0');
 img.hidden=true;img.removeAttribute('src');callbacks[0]();assert.equal(box.getAttribute('aria-disabled'),'true');assert.equal(box.tabIndex,-1);
 assert.match(box.title,/尚未取得/);
 assert.match(readFileSync('src/camera_viewer.css','utf8'),/aria-disabled="true"\] \.camera-open-hint/);
});

test('skills successful list keeps native rows and stale success cannot erase a newer failure',async()=>{
 const item={id:'fixture',title:'Fixture skill',summary:'Recorded content',kind:'tool',model:'fixture-model',environment:'fixture-env',tags:[],author:{name:'Researcher',public_id:'fixture'},updated:'2026-01-01'};
 const pending=[],ui=skillsFixture(()=>{const gate=defer();pending.push(gate);return gate.promise;});
 pending[0].resolve({items:[item],total:1});await flush();
 assert.match(ui.document.querySelector('#skills-list').textContent,/Fixture skill/);
 assert.match(ui.document.querySelector('#skill-count').textContent,/1.*1/);
 ui.click('[data-view=mine]');ui.click('[data-view=trash]');
 pending[2].reject(Error('new failure'));await flush();pending[1].resolve({items:[item],total:1});await flush();
 assert.equal(ui.document.querySelector('#skills-read-status').dataset.state,'error');
 assert.equal(ui.document.querySelector('#skills-list').textContent,'');
 assert.equal(ui.document.querySelector('#skill-count').textContent,'尚未取得列表');
});
test('skills malformed response is an error rather than a false empty result',async()=>{
 const ui=skillsFixture(async()=>({items:null,total:0}));await flush();
 assert.equal(ui.document.querySelector('#skills-read-status').dataset.state,'error');
 assert.match(ui.document.querySelector('#community-message').textContent,/响应无效/);
 assert.equal(ui.document.querySelector('#skills-list').textContent,'');
});

test('skills script remains usable with previous HTML during a static rollout',async()=>{
 const gate=defer(),ui=skillsFixture(()=>gate.promise,{legacy:true});
 assert.equal(ui.document.querySelector('#skills-list').getAttribute('aria-busy'),'true');
 gate.resolve({items:[],total:0});await flush();
 assert.match(ui.document.querySelector('#skills-list').textContent,/暂无共享技能/);
 assert.equal(ui.document.querySelector('#skills-list').getAttribute('aria-busy'),'false');
 assert.equal(ui.calls.filter(x=>x.url.startsWith('/api/skills')).length,1);
});
