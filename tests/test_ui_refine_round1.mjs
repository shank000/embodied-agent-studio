// Offline DOM and CSS contracts, not browser pixel/click acceptance.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import postcss from 'postcss';
import {parseHTML} from 'linkedom';
import {cameraDisplayLabel} from '../src/camera_labels.js';

function cameras(){
  const {document}=parseHTML('<div class="view-switch"></div><div class="viewport-bottom"><span></span></div><button id="view-reset"></button><div class="camera-grid"></div>');
  const commands=[],context=vm.createContext({cameraDisplayLabel,document,$:s=>document.querySelector(s),operate:p=>commands.push(p)});
  const source=fs.readFileSync('src/main.js','utf8');vm.runInContext(source.slice(source.indexOf('const defaultViews='),source.indexOf('const environmentBudget=')),context);
  return {document,context,commands};
}
test('known sensor links have short display names; IDs, source labels, URLs and command values remain exact',()=>{
  const f=cameras(),ids=['robot0_left_realsense_link_Camera_0_e5da5ed82c','robot0_right_realsense_link_Camera_0_abcdef','robot0_zed_link_Camera_0_abc'];
  const presets=ids.map(id=>({id,label:id}));f.context.state={backend:{capabilities:['view']},view_presets:presets};f.context.ids=ids;
  const before=JSON.stringify(presets);
  vm.runInContext("renderViewPresets(state);renderObservationCameras(ids,'agent',{observation_id:'exact-observation'},true)",f.context);
  const buttons=[...f.document.querySelectorAll('.view-switch button')];
  assert.deepEqual(buttons.map(n=>n.textContent),['左腕','右腕','头部']);
  for(const [i,button] of buttons.entries()){
    assert.equal(button.dataset.view,ids[i]);assert.equal(button.title,ids[i]);button.click();assert.equal(f.commands[i].view,ids[i]);
    const img=f.document.querySelectorAll('.camera-grid img')[i];assert.equal(img.dataset.camera,ids[i]);assert.ok(img.src.includes(encodeURIComponent(ids[i])));
    assert.equal(img.closest('figure').querySelector('figcaption').title,ids[i]);
  }
  assert.equal(JSON.stringify(presets),before);
  assert.equal(cameraDisplayLabel('robot0:left_realsense_link:Camera:0'),'左腕');
  for(const id of ['custom_left_camera','left_realsense_fake','用户 · 相机'])assert.equal(cameraDisplayLabel(id),id,'unknown cameras are not assigned an invented role');
  assert.equal(cameraDisplayLabel('custom_id','用户 · 原名'),'用户 · 原名');
});
test('load history is disclosed without repeating stage chips, and real failures remain outside the disclosure',()=>{
  const {document}=parseHTML('<section id="tieract-context"></section><aside id="studio-library"></aside>');
  let submitted=0;const context=vm.createContext({document,window:{addEventListener(){}},setInterval(){},Date,request:()=>submitted++,state:{backend_switching:false}});
  vm.runInContext(fs.readFileSync('src/loading_progress.js','utf8').replace(/\bexport /g,''),context);
  vm.runInContext('initLoadingProgress({request,getState:()=>state})',context);
  context.state.load_operation={id:'exact-load',status:'failed',stage:'failed',elapsed_s:12.5,target:{engine_id:'omnigibson',scene_id:'Rs_int',task_id:'store_batteries'},error:'真实错误 · 原始 SDK exception',history:[{stage:'runtime'},{stage:'scene'}]};
  vm.runInContext('renderLoadingProgress(state)',context);
  const details=document.querySelector('.loading-details');assert.equal(details.hasAttribute('open'),false);
  assert.equal(document.querySelector('.loading-error').closest('details'),null);
  assert.equal(document.querySelector('.loading-error').textContent,context.state.load_operation.error);
  details.open=true;assert.deepEqual([...details.querySelectorAll('li')].map(n=>n.textContent),['启动运行时','加载机器人与场景']);
  assert.match(details.textContent,/store_batteries/);assert.equal(submitted,0);
});
test('login keeps its illustration, working form contract and visible maintenance entry',()=>{
  const {document}=parseHTML(fs.readFileSync('web/login/index.html','utf8'));
  const entry = document.querySelector('.login-space');
  assert.equal(entry.getAttribute('aria-labelledby'), 'login-title');
  assert.equal(entry.querySelector('#login-title').textContent, '开始你的下一次探索');
  assert.equal(document.querySelector('.scene img').getAttribute('src'), '/login/assets/tieract-arm-original.png');
  assert.equal(entry.querySelector('#login-form').getAttribute('action'), '/login/session');
  assert.equal(document.querySelector('#guest-enter').getAttribute('type'),'button');
  assert.equal(document.querySelector('script').getAttribute('src'),'/login/assets/login.js');
  assert.equal(document.querySelectorAll('.scene img').length, 1);
  assert.equal(document.querySelector('.maintainer-entry').closest('[hidden]'),null);
});
test('workbench keeps fixed controls and semantic tokens, and login actions retain a visible focus ring',()=>{
  const css=fs.readFileSync('src/tieract.css','utf8');
  assert.match(css,/studio-dock-focused #workspace-view\{display:none!important/);
  assert.match(css,/\.agent-heading\{position:sticky;top:0/);
  assert.doesNotMatch(css,/studio-portrait-frame/);
  assert.match(css,/\.camera-grid\{display:grid;grid-template-columns:repeat\(3,minmax\(0,1fr\)\)/);
  const problems=[];
  postcss.parse(css).walkDecls(d=>{
    if(d.prop==='font-size'&&!['var(--font-title)','var(--font-body)','var(--font-meta)','inherit','100%'].includes(d.value))problems.push(d.toString());
    if(/^(border(?:-(?:left|right|top|bottom))?|outline)(?:-width)?$/.test(d.prop)&&/(?<![\d.])[1-9]\d*(?:\.\d+)?px/.test(d.value))problems.push(d.toString());
    if(/#[\da-f]{3,8}\b|\brgba?\(/i.test(d.value))problems.push('raw color ' + d.toString());
  });
  assert.deepEqual(problems,[]);
  const login = postcss.parse(fs.readFileSync('web/login/login.css', 'utf8'));
  const focusRing = login.nodes.find(rule => rule.selector === 'button:focus-visible,a:focus-visible,summary:focus-visible');
  assert.match(focusRing?.nodes.find(decl => decl.prop === 'outline')?.value, /^2px solid var\(--indigo-11\)$/);
  const input = login.nodes.find(rule => rule.selector === '.input-wrap input');
  assert.ok(Number.parseFloat(input?.nodes.find(decl => decl.prop === 'height')?.value) >= 44);
});


test('ordinary load message moves into details as its original node; errors return visibly to their original region',()=>{
  const {document}=parseHTML('<section id="tieract-context"><div id="feedback"><p id="simulator-message">正在准备原生环境</p></div></section><aside id="studio-library"></aside>');
  let onClass;const message=document.querySelector('#simulator-message');
  const scope=vm.createContext({document,window:{addEventListener(){}},setInterval(){},Date,MutationObserver:class{constructor(fn){onClass=fn;}observe(){}},request(){throw new Error('no request expected');},state:{}});
  vm.runInContext(fs.readFileSync('src/loading_progress.js','utf8').replace(/\bexport /g,''),scope);
  vm.runInContext('initLoadingProgress({request,getState:()=>state})',scope);
  scope.state.load_operation={id:'load',status:'running',stage:'runtime',elapsed_s:1};vm.runInContext('renderLoadingProgress(state)',scope);
  assert.equal(document.querySelector('.loading-details #simulator-message'),message);
  assert.equal(message.textContent,'正在准备原生环境');
  message.classList.add('error');message.textContent='原始 · 未裁剪错误';onClass();
  assert.equal(message.parentElement.id,'feedback');assert.equal(message.textContent,'原始 · 未裁剪错误');
  scope.state.load_operation.status='succeeded';vm.runInContext('renderLoadingProgress(state)',scope);assert.equal(message.parentElement.id,'feedback');
  message.classList.remove('error');scope.state={workspace:{queue:{status:'waiting',reason:'容量已满'}}};vm.runInContext('renderLoadingProgress(state)',scope);assert.ok(message.closest('details'));
  scope.state={ready:true};vm.runInContext('renderLoadingProgress(state)',scope);assert.equal(message.parentElement.id,'feedback');
});
