// Current scene presentation; no requests, rendering SDK, or task execution.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {dom} from './dom_fixture.mjs';
const source=readFileSync(new URL('../src/research.js',import.meta.url),'utf8').replace(/^(?:import .*|export\s+\{[^}]*\}\s+from\s+['"][^'"]+['"]);[ \t]*$/gm,'').replace(/^export /gm,'');
function fixture(){
 const {document}=dom('<strong id="evaluation-name"></strong><p id="evaluation-criterion"></p><span id="evaluation-result"></span><dl id="evaluation-summary" hidden></dl><div id="evaluation-stages"></div><div id="evaluation-evidence"></div>');
 const context=vm.createContext({document,taskGraphMarkup:()=>''});vm.runInContext(source,context);
 return {document,render(evaluation,snapshot){context.evaluation=evaluation;context.snapshot=snapshot;vm.runInContext('renderSceneEvaluation(evaluation,snapshot)',context);return document.querySelector('#evaluation-result');}};
}
const native={task_id:'open_drawer',name:'打开抽屉',criterion:'打开距离 ≥ 0.18 m',source:'mujoco_privileged_state',version:'task-evaluation-v2',success:false,checks:[{key:'open',label:'打开距离',actual:0.02,expected:'≥ 0.18 m',passed:false,unit:'m'}]};
const current={ready:true,backend:{engine_id:'mujoco',evaluator_source:'mujoco_privileged_state'}};
test('live false means unmet conditions; true and unknown reflect only real evaluator fields',()=>{
 const f=fixture(),before=structuredClone(native);
 let result=f.render(native,current);assert.equal(result.textContent,'条件未满足');assert.equal(result.className,'pending');
 const detail=f.document.querySelector('#evaluation-evidence').innerHTML;assert.match(detail,/打开距离/);assert.match(detail,/0.02 m/);assert.match(detail,/≥ 0.18 m/);
 result=f.render({...native,success:true},current);assert.equal(result.textContent,'环境验收通过');assert.equal(result.className,'success');
 result=f.render({...native,success:null},current);assert.equal(result.textContent,'未记录环境验收');assert.equal(result.className,'');
 result=f.render({...native,success:true},undefined);assert.equal(result.textContent,'未记录环境验收');assert.equal(result.className,'');
 result=f.render({...native,success:true},{ready:true});assert.equal(result.textContent,'未记录环境验收');
 assert.deepEqual(native,before);
});
test('retained success on disconnect, explicit invalid evaluation and mismatched source never becomes current success',()=>{
 for(const [evaluation,snapshot] of [
  [{...native,success:true},{...current,ready:false,error:'native worker disconnected'}],
  [{...native,success:true},{...current,evaluation_valid:false}],
  [{...native,success:true,valid:false},current],
  [{...native,success:true,error:'original evaluator error'},current],
  [{...native,success:true,source:'model_claim'},current]
 ]){
  const f=fixture(),before=JSON.stringify([evaluation,snapshot]),result=f.render(evaluation,snapshot);
  assert.equal(result.textContent,'当前评价不可用');assert.equal(result.className,'error');
  assert.equal(JSON.stringify([evaluation,snapshot]),before,'raw source evidence and error stay unchanged');
  if(snapshot.error)assert.equal(result.title,snapshot.error);
  if(evaluation.error)assert.equal(result.title,evaluation.error);
 }
});
test('loading, no record and model completion cannot synthesize a green physical verdict; recovery clears old error',()=>{
 const f=fixture();let result=f.render({...native,success:true},{...current,ready:false,backend_switching:true});
 assert.equal(result.textContent,'等待环境评价');assert.equal(result.className,'');
 result=f.render(null,{...current,agent:{status:'model_done'}});assert.equal(result.className,'');assert.notEqual(result.textContent,'环境验收通过');
 result=f.render({...native,success:true},{...current,ready:false,error:'old disconnect'});assert.equal(result.className,'error');
 result=f.render(native,current);assert.equal(result.className,'pending');assert.equal(result.title,'条件未满足');
 result=f.render({...native,success:true},current);assert.equal(result.className,'success');
});

test('native camera ratios place captions at image bounds; a compact hint retains original click/full-name/error behavior',()=>{
 const {document,window}=dom('<section id="camera-panel"><div class="camera-grid"><figure><div><img data-camera="robot0:head:Camera:0" src="/frame" alt="头部相机"><span hidden>等待观察</span></div><figcaption title="robot0:head:Camera:0"><span>头部</span></figcaption></figure></div></section><span id="observation-time">第 1 次</span><button id="agent-stop" disabled></button><button id="policy-stop" disabled></button>');
 const img=document.querySelector('.camera-grid img'),box=img.parentElement,figure=img.closest('figure'),observers=[];
 Object.assign(img,{complete:true,naturalWidth:640,naturalHeight:426});
 const cameraSource=readFileSync(new URL('../src/camera_viewer.js',import.meta.url),'utf8').replace(/^import .*;\s*$/gm,'').replace(/^export /gm,'');
 vm.runInNewContext(cameraSource+';initCameraViewer();',{document,MutationObserver:class{constructor(fn){observers.push(fn);}observe(){}},ResizeObserver:class{observe(){}}});
 assert.equal(figure.style.getPropertyValue('--camera-ratio'),String(640/426));assert.equal(box.style.getPropertyValue('--camera-aspect'),'640 / 426');
 assert.equal(box.querySelector('.camera-open-hint').textContent,'↗');assert.equal(box.getAttribute('aria-label'),'放大查看头部');
 assert.equal(figure.querySelector('figcaption').title,'robot0:head:Camera:0');assert.equal(box.getAttribute('tabindex'),'0');
 const dialog=document.querySelector('#camera-viewer');let opens=0;dialog.showModal=()=>{dialog.open=true;opens++;};
 dialog.close=()=>{dialog.open=false;};
 // Opening uses the exact original observation src; the ratio/hint never changes it.
 box.dispatchEvent(new window.Event('click',{bubbles:true}));assert.equal(opens,1);assert.equal(dialog.querySelector('.camera-viewer-stage img').getAttribute('src'),'/frame');
 img.naturalWidth=0;observers[0]();assert.equal(box.getAttribute('aria-disabled'),'true');assert.equal(box.getAttribute('tabindex'),'-1');
 assert.equal(box.querySelector('.camera-open-hint').textContent,'图像不可用 / 请更新观察');assert.equal(box.title,'图像不可用 / 请更新观察');
});

test('live summary shows only the native unmet height and hold, with no generic validity filler',()=>{
 const evaluation={...native,checks:[
  {key:'state_finite',label:'物理状态数值有效',actual:true,expected:true,passed:true},
  {key:'cube_height',label:'红块离桌面高度',actual:0.023928,expected:'> 0.08',unit:'m',passed:false},
  {key:'hold_duration',label:'物理条件连续满足的仿真时间',actual:0,expected:'>= 0.3',unit:'s',passed:false}
 ],hold_s:0,required_hold_s:0.3};
 const before=JSON.stringify(evaluation),f=fixture();f.render(evaluation,current);
 const summary=f.document.querySelector('#evaluation-summary');assert.equal(summary.hidden,false);
 assert.equal(summary.children.length,2);assert.match(summary.textContent,/23\.9 mm/);assert.match(summary.textContent,/> 80 mm/);
 assert.match(summary.textContent,/0 s/);assert.match(summary.textContent,/>= 0.3 s/);assert.doesNotMatch(summary.textContent,/物理状态数值有效/);
 assert.equal(summary.querySelectorAll('.pending').length,2);assert.equal(summary.querySelectorAll('dt').length,2,'hold is not duplicated from top-level fields');
 assert.match(f.document.querySelector('#evaluation-evidence').textContent,/物理状态数值有效/,'complete original table remains');
 assert.equal(JSON.stringify(evaluation),before);
});

test('hold-only failure stays a single condition; only when all checks pass do measured values become the summary',()=>{
 const f=fixture(),checks=[
  {key:'state_finite',label:'物理状态数值有效',actual:true,expected:true,passed:true},
  {key:'height',label:'高度',actual:0.12,expected:'> 0.08 m',unit:'m',passed:true},
  {key:'speed',label:'移动速度',actual:0.01,expected:'< 0.05',unit:'m/s',passed:true},
  {key:'hold_duration',label:'持续时间',actual:0.1,expected:'>= 0.3',unit:'s',passed:false}
 ];
 f.render({...native,checks},current);const summary=f.document.querySelector('#evaluation-summary');
 assert.equal(summary.children.length,1);assert.equal(summary.querySelector('dt').textContent,'持续时间');
 const done={...native,success:true,checks:checks.map(check=>check.key==='hold_duration'?{...check,actual:.3,passed:true}:check)};
 f.render(done,current);assert.equal(summary.children.length,3);assert.doesNotMatch(summary.textContent,/物理状态数值有效/);
 assert.match(summary.textContent,/120 mm/);assert.doesNotMatch(summary.textContent,/m m/);assert.equal(summary.querySelectorAll('.passed').length,3);
 f.render({...native,success:true,checks:[checks[0]]},current);assert.equal(summary.hidden,true,'no generic filler when there is no measurement to summarize');
});

test('summary preserves missing values, zero and escaped long labels without deriving a threshold or success',()=>{
 const f=fixture(),label='较长的原生条件名称 <img src=x onerror=alert(1)> / 必须完整换行';
 f.render({...native,checks:[{key:'missing',label,actual:null,expected:undefined,passed:false}],hold_seconds:0,required_hold_seconds:.3},current);
 const summary=f.document.querySelector('#evaluation-summary');assert.equal(summary.children.length,2);
 assert.equal(summary.querySelector('dt').textContent,label);assert.equal(summary.querySelector('strong').textContent,'未记录');
 assert.match(summary.children[0].textContent,/要求 未记录/);assert.equal(summary.querySelectorAll('img').length,0);
 assert.match(summary.children[1].textContent,/0 s/);assert.match(summary.children[1].textContent,/0.3 s/);
 assert.equal(summary.children[1].className,'unknown','time fields alone do not supply a passed flag');
 f.render({...native,checks:[],hold_s:null,required_hold_s:.3},current);
 assert.equal(summary.querySelector('strong').textContent,'未记录');assert.equal(summary.querySelectorAll('.passed,.pending').length,0);
 f.render({...native,checks:[],hold_s:null,required_hold_s:null},current);assert.equal(summary.hidden,true,'wholly absent time values do not create an empty filler');
});

test('invalid or retained scene evidence never appears as current summary; recovery uses the unchanged native checks',()=>{
 const f=fixture(),evaluation={...native,success:true};f.render(evaluation,current);
 const summary=f.document.querySelector('#evaluation-summary');assert.equal(summary.hidden,false);
 for(const snapshot of [{...current,ready:false,error:'native exited'},{...current,backend_switching:true},{...current,evaluation_valid:false}]){
  f.render(evaluation,snapshot);assert.equal(summary.hidden,true);assert.equal(summary.textContent,'');
  assert.match(f.document.querySelector('#evaluation-evidence').textContent,/打开距离/,'raw full evidence retained');
 }
 f.render(native,current);assert.equal(summary.hidden,false);assert.match(summary.textContent,/20 mm/);
});

test('summary millimetres are display-only; raw evidence and native verdict stay unchanged',()=>{
 const f=fixture(),evaluation={...native,checks:[{key:'height',label:'高度',actual:0.023928,expected:'> 0.08 m',unit:'m',passed:false},{key:'speed',label:'移动速度',actual:0.01,expected:'< 0.05',unit:'m/s',passed:false}]};
 const before=JSON.stringify(evaluation);f.render(evaluation,current);
 const summary=f.document.querySelector('#evaluation-summary').textContent,raw=f.document.querySelector('#evaluation-evidence').textContent;
 assert.match(summary,/23\.9 mm/);assert.match(summary,/> 80 mm/);assert.match(summary,/0\.01 m\/s/);
 assert.match(raw,/0\.023928 m/);assert.match(raw,/> 0\.08 m/);assert.equal(JSON.stringify(evaluation),before);
 assert.equal(f.document.querySelector('#evaluation-result').textContent,'条件未满足');
});
