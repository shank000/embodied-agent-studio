// Source/DOM contracts only: no browser, simulator, model or network requests.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import postcss from 'postcss';
import {parseHTML} from 'linkedom';
import {dom} from './dom_fixture.mjs';
import {cameraDisplayLabel} from '../src/camera_labels.js';
import {createRouterEditor} from '../src/model_router.js';
import {diagnosticMessage} from '../src/model_diagnostics.js';
import {capabilityReadNote,capabilitySettingText,reasoningSourceLink} from '../src/model_reasoning.js';


test('pinned Radix scales retain all twelve steps exactly once, including 10/11/12',()=>{
  const scales=JSON.parse(fs.readFileSync(new URL('../src/vendor/radix-colors/scales.json',import.meta.url),'utf8'));
  const css=fs.readFileSync(new URL('../src/radix.css',import.meta.url),'utf8'),values=new Map();
  postcss.parse(css).walkDecls(d=>{assert.ok(!values.has(d.prop),`duplicate ${d.prop}`);values.set(d.prop,d.value);});
  for(const [family,scale] of Object.entries(scales))for(let n=1;n<=12;n++){
    const cssName=family.endsWith('A')?`${family.slice(0,-1)}-a${n}`:`${family}-${n}`;
    assert.equal(values.get('--'+cssName),scale[family+n],cssName);
  }
  // Independent anchors for the suffix-truncation regression.
  for(const [key,value] of Object.entries({'slate-1':'#fcfcfd','slate-2':'#f9f9fb','slate-10':'#80838d','slate-11':'#60646c','slate-12':'#1c2024','indigo-9':'#3e63dd','indigo-10':'#3358d4','indigo-11':'#3a5bc7','indigo-12':'#1f2d5c','white-a12':'rgba(255, 255, 255, 0.95)'}))assert.equal(values.get('--'+key),value);
  assert.equal([...values.keys()].filter(key=>/-(?:a)?0$/.test(key)).length,0);
  assert.equal(fs.readFileSync(new URL('../public/ui/radix.css',import.meta.url),'utf8'),css);
});

test('long native camera labels keep full titles and the exact command ID',()=>{
  const {document}=parseHTML('<div class="view-switch"></div><div class="viewport-bottom"><span></span></div><button id="view-reset"></button>');
  const source=fs.readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
  const actions=[],id='robot0_left_realsense_link_Camera_0_e5da5ed82c',label=id.repeat(3);
  const context=vm.createContext({cameraDisplayLabel,document,$:s=>document.querySelector(s),operate:command=>actions.push(command)});
  vm.runInContext(source.slice(source.indexOf('const defaultViews='),source.indexOf('const environmentBudget=')),context);
  context.current={backend:{capabilities:['view','observe']},view_presets:[{id,label}]};
  vm.runInContext('renderViewPresets(current)',context);
  const button=document.querySelector('.view-switch button');
  assert.equal(button.textContent,'左腕');assert.equal(button.title,`${label}\n${id}`);assert.equal(button.dataset.view,id);
  assert.equal(actions.length,0);button.click();assert.equal(actions[0].view,id);assert.equal(actions[0].action,'view');
  const css=fs.readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8');
  assert.match(css,/\.view-switch button\{[^}]*max-width:140px[^}]*text-overflow:ellipsis/);
  assert.match(css,/\.viewport-header \.view-switch\{[^}]*min-width:0[^}]*overflow-x:auto/);
  assert.match(css,/\.render-info\{flex:0 0 auto/);
});

test('result metadata preserves user middle dots, long values and raw text without HTML interpretation',()=>{
  const {document}=parseHTML('<dl id="metadata"></dl>');globalThis.document=document;
  const entries=[['模型','organization/model·experimental'],['实验','用户名称 · 第一期'],['诊断','<script>do not execute</script> '+ '真实输出·'.repeat(300)]];
  const original=JSON.stringify(entries),root=document.querySelector('dl');
  const source=fs.readFileSync(new URL('../src/research.js',import.meta.url),'utf8');
  const code=source.slice(source.indexOf('export function appendResultMetadata('),source.indexOf('function renderResultAnalysis(')).replace('export ','');
  const scope=vm.createContext({document,root,entries});vm.runInContext(code+';appendResultMetadata(root,entries);',scope);
  assert.deepEqual([...root.querySelectorAll('dd')].map(node=>node.textContent),entries.map(row=>row[1]));
  assert.equal(root.querySelector('script'),null);assert.equal(JSON.stringify(entries),original);
});

test('timeline grid preserves 25 percent positions and distinct half-pixel tick/background colors',()=>{
  for(const file of ['router_trace.css','tieract.css']){
    const tracks=[];postcss.parse(fs.readFileSync(new URL('../src/'+file,import.meta.url),'utf8')).walkRules(rule=>{if(rule.selector.endsWith('.trace-track'))rule.walkDecls('background',d=>tracks.push(d.value));});
    assert.ok(tracks.length);for(const value of tracks){assert.match(value,/var\(--slate-2\)/);assert.match(value,/var\(--slate-6\)/);assert.match(value,/calc\(25% - 0\.5px\)/);}
  }
});

test('Router inline label retains the original checkbox and change handler when expanding targets',()=>{
  const {document,Event}=dom('<form id="agent-config-form"><div id="probability-router-editor"></div></form>');
  const root=document.querySelector('#probability-router-editor');let changes=0;const editor=createRouterEditor(root,()=>changes++);editor.load();
  const checkbox=root.querySelector('[data-router=enabled]'),label=checkbox.parentElement;
  assert.equal(label.tagName,'LABEL');assert.equal(label.textContent,'启用 Router');assert.equal(checkbox.closest('form').id,'agent-config-form');
  const prior=changes;checkbox.checked=true;root.dispatchEvent(new Event('change'));
  assert.ok(changes>prior);assert.equal(root.querySelector('[data-router=settings]').hidden,false);assert.equal(root.querySelector('[data-router=enabled]'),checkbox);
  const css=fs.readFileSync(new URL('../src/tieract.css',import.meta.url),'utf8');
  assert.match(css,/#agent-config-dialog \.router-enable\{[^}]*flex-direction:row;justify-content:flex-start;align-items:center/);
});

test('capability status is concise when known and preserves complete unverified failure details',()=>{
  const {document}=parseHTML('<p id="model-capability-help"></p>');
  const source=fs.readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
  const scope=vm.createContext({document,$:s=>document.querySelector(s),connectionEvidence:{status:'unknown',label:'推理连接未验证'},diagnosticMessage,capabilityReadNote,capabilitySettingText,reasoningSourceLink});
  vm.runInContext(source.slice(source.indexOf('function renderCapabilityStatus('),source.indexOf('function renderModelCapabilities(')),scope);
  const help=document.querySelector('p');scope.data={verified:true,message:'旧的较长模型目录教程',source_url:'https://example.invalid/official',levels:['high']};
  vm.runInContext("renderCapabilityStatus(data,'Codex 模型目录','high',true)",scope);
  assert.equal(help.querySelector('[data-status=recorded]').textContent,'能力已记录');
  assert.equal(help.querySelector('[data-status=unknown]').textContent,'推理连接未验证');
  assert.equal(help.querySelector('.capability-source').textContent,'来源：Codex 模型目录');assert.ok(help.title.includes(scope.data.source_url));
  const failure='读取失败：Codex capacity · <native error>\n'+ '完整原因'.repeat(100);scope.data={verified:false,levels:null,message:failure};const before=JSON.stringify(scope.data);
  vm.runInContext("renderCapabilityStatus(data,'尚未确认',null,false)",scope);
  assert.ok(help.textContent.includes(failure));assert.equal(JSON.stringify(scope.data),before);
  assert.equal(help.querySelector('[data-status=recorded]'),null,'failed lookup does not leave the previous verified status');
  assert.equal(help.querySelector('.capability-detail').textContent,failure,'native error remains text, with full line breaks');
});
