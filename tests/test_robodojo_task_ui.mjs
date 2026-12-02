// DOM contracts for real catalog rendering; no simulator, model, or server starts.
import {dom} from './dom_fixture.mjs';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

function setup(file){
 const {document}=dom(`<select id="scene-select"></select><select id="task-select"></select>
 <select id="rsi-protocol-scene"></select><select id="rsi-protocol-task"></select>
 <input id="scene-seed" value="0"><button id="reset"></button><button id="apply-scene"></button>
 <p id="scene-description"></p><button id="task-budget-apply"></button><p id="rsi-criterion"></p>`);
 const scope=vm.createContext({console,document,window:{addEventListener(){}},recordDisplayName:()=>''});
 const source=readFileSync(new URL('../src/'+file,import.meta.url),'utf8').replace(/^(?:import .*|export\s+\{[^}]*\}\s+from\s+['"][^'"]+['"]);[ \t]*$/gm,'').replace(/\bexport /g,'');
 if(file==='research.js'){
  const library=readFileSync(new URL('../src/task_library.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'').replace(/\bexport /g,'');
  vm.runInContext('Object.assign(globalThis,(()=>{'+library+';return {renderTaskChoices,renderTaskGuide};})());',scope);
 }
 vm.runInContext(source,scope);
 return {scope,document,run:code=>vm.runInContext(code,scope)};
}
const blocked={id:'fold_clothes',name:'折叠衣物',supported:false,compatibility_code:'material_migration',reason:'布料材料迁移尚未验证 adhesion=0.1',tasks:['fold_clothes'],description:'官方任务'};
const enabled={id:'stack_bowls',name:'叠碗',supported:true,tasks:['stack_bowls'],description:'官方任务'};
for(const [file,fn] of [['research.js','options'],['rsi.js','selectOptions']]){
 test(`${file} retains blocked task id, disables selection and exposes an understandable reason`,()=>{
  const {scope,document,run}=setup(file);scope.items=[enabled,blocked];
  run(`${fn}(document.querySelector('#scene-select'),items)`);
  const rows=document.querySelector('#scene-select').options;
  assert.equal(rows.length,2);assert.equal(rows[0].disabled,false);assert.equal(rows[0].textContent,'叠碗');
  assert.equal(rows[1].value,'fold_clothes');assert.equal(rows[1].disabled,true);
  assert.equal(rows[1].textContent,'折叠衣物（材料迁移未完成）');assert.equal(rows[1].title,blocked.reason);
 });
 test(`${file} clears the unavailable state when official 5.1 catalog replaces research catalog`,()=>{
  const {scope,document,run}=setup(file);scope.items=[enabled,blocked];
  run(`${fn}(document.querySelector('#scene-select'),items)`);
  scope.items=[{...blocked,supported:true,reason:undefined,compatibility_code:undefined}];
  run(`${fn}(document.querySelector('#scene-select'),items)`);
  const option=document.querySelector('#scene-select').options[0];
  assert.equal(option.disabled,false);assert.equal(option.title,'');assert.equal(option.textContent,'折叠衣物');
 });
 test(`${file} task dropdown preserves catalog restrictions`,()=>{
  const {scope,document,run}=setup(file);scope.data={engine_id:'robodojo',scenes:[enabled,blocked],tasks:{stack_bowls:enabled,fold_clothes:blocked}};
  run('catalog=data');
  const rsi=file==='rsi.js',scene=document.querySelector(rsi?'#rsi-protocol-scene':'#scene-select');
  run(`${fn}(document.querySelector('${rsi?'#rsi-protocol-scene':'#scene-select'}'),data.scenes)`);
  scene.value='fold_clothes';
  run(rsi?'fillTasks()':"tasksFor('fold_clothes',document.querySelector('#task-select'),'fold_clothes')");
  const option=document.querySelector(rsi?'#rsi-protocol-task':'#task-select').options[0];
  assert.equal(option.disabled,true);assert.equal(option.title,blocked.reason);
  if(rsi)assert.equal(document.querySelector('#rsi-criterion').textContent,blocked.reason);
 });
}
test('a restored unavailable workbench selection cannot be applied; changing back enables it',()=>{
 const {scope,document,run}=setup('research.js');scope.data={engine_id:'robodojo',scenes:[enabled,blocked],tasks:{stack_bowls:enabled,fold_clothes:blocked}};
 run("catalog=data;researchControlsLocked=false;options(document.querySelector('#scene-select'),data.scenes,'fold_clothes');tasksFor('fold_clothes',document.querySelector('#task-select'),'fold_clothes');updateSceneInfo()");
 assert.equal(document.querySelector('#apply-scene').disabled,true);assert.equal(document.querySelector('#scene-description').textContent,blocked.reason);
 run("document.querySelector('#scene-select').value='stack_bowls';tasksFor('stack_bowls',document.querySelector('#task-select'),'stack_bowls');updateSceneInfo()");
 assert.equal(document.querySelector('#apply-scene').disabled,false);
});
