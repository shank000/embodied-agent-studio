import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {createCatalogModelPicker,managedCatalogRef} from '../src/catalog_model_picker.js';
import {dom} from './dom_fixture.mjs';
import {mountPageNavigation} from './page_navigation_fixture.mjs';

const html=readFileSync(new URL('../index.html',import.meta.url),'utf8');
const flush=async()=>{for(let i=0;i<30;i++)await Promise.resolve();};
const scene={engine_id:'mujoco',scenes:[{id:'table',name:'Table',tasks:['lift_red']}],tasks:{lift_red:{name:'Lift',instruction:'Lift red',criterion:'native height'}}};
const benchmark={tasks:[],dimensions:[],embodiments:[],readiness:{ready:false},state:{active:false},history:[]};
function setup(file,{visible=false,initialHash='',state={ready:true},respond}={}){
  const {document,window,Event}=dom(html),calls=[],errors=[];
  let navigation;
  if(file==='rsi.js'||file==='harnesspai.js'){
    for(const button of document.querySelectorAll('.workspace-nav [data-page]')){
      button.addEventListener('click',()=>{document.querySelector('#rsi-view').hidden=button.dataset.page!=='rsi';});
    }
    navigation=mountPageNavigation(document,window,visible?'#/rsi/experiments':initialHash);
  }
  const fixtures={
    '/api/scenes':scene,
    '/api/research/defaults':{agent:{provider:'codex',model:'fixture'},policy:{}},
    '/api/research/methods':[],'/api/research/protocols':[],'/api/research/experiments':[],
    '/api/benchmarks/robodojo':benchmark,
    '/api/harnesspai':{ready:true,example:'def run(ctx): pass',scenes:{table:{name:'Table',tasks:['lift_red']}},tasks:scene.tasks,versions:[],state:{}},
    '/openapi.json':{components:{schemas:{ProgramValidation:{properties:{mode:{enum:['auto','evolve','validate']}}}}}}
  };
  const scope=vm.createContext({createCatalogModelPicker,managedCatalogRef,document,window,console,Event,CustomEvent:window.CustomEvent,
    renderRunVideo(){},renderRunTimer(){},runVideoMarkup(){return '';},
    fixtureCallbacks:{toast:value=>errors.push(value),getState:()=>state},
    fetch:async(url,options={})=>{
      calls.push({url,options});
      const value=respond?await respond(url,fixtures):fixtures[url];
      if(value instanceof Error)throw value;
      assert.notEqual(value,undefined,'unmocked request '+url);
      return {ok:true,status:200,json:async()=>structuredClone(value)};
    }
  });
  const source=readFileSync(new URL('../src/'+file,import.meta.url),'utf8')
    .replace(/^import .*;\s*$/gm,'').replace(/\bexport /g,'');
  vm.runInContext(source,scope);
  const run=code=>vm.runInContext(code,scope);
  const click=selector=>document.querySelector(selector).dispatchEvent(new Event('click',{bubbles:true}));
  return {document,window,scope,state,calls,errors,run,click,navigation};
}
test('RSI hidden initialization binds controls without archive requests; first entry loads once',async()=>{
  const ui=setup('rsi.js');await ui.run('initRsi(fixtureCallbacks)');await flush();
  assert.deepEqual(ui.calls,[]);assert.equal(ui.document.querySelector('#rsi-save').disabled,true);
  ui.navigation.go('rsi');await flush();assert.equal(ui.calls.length,0);
  ui.navigation.go('rsi/experiments');ui.navigation.go('rsi');ui.navigation.go('rsi/experiments');await flush();
  assert.equal(ui.calls.length,5);assert.deepEqual(ui.errors,[]);
  assert.equal(ui.document.querySelector('#rsi-save').disabled,false);
  assert.match(ui.document.querySelector('#rsi-agent-json').value,/fixture/);
  ui.navigation.go('rsi');ui.navigation.go('rsi/experiments');await flush();assert.equal(ui.calls.length,5);
  ui.click('#rsi-refresh');await flush();assert.equal(ui.calls.length,10);
});
test('RSI visible first entry loads immediately; background active jobs hydrate while hidden',async()=>{
  for(const visible of [true,false]){
    const ui=setup('rsi.js',{visible,state:{ready:true,research:{active:!visible,run_id:'run',status:'running',step:2}}});
    await ui.run('initRsi(fixtureCallbacks)');
    if(!visible){assert.equal(ui.calls.length,0);ui.run('renderRsi(fixtureCallbacks.getState())');}
    await flush();assert.equal(ui.calls.length,5);assert.deepEqual(ui.errors,[]);
    ui.run('renderRsi(fixtureCallbacks.getState())');await flush();assert.equal(ui.calls.length,5);
    if(!visible){assert.equal(ui.document.querySelector('#rsi-run-stop').disabled,false);assert.match(ui.document.querySelector('#rsi-run-status').textContent,/运行/);}
  }
});
test('RSI failed first entry remains locked and retries on later entry',async()=>{
  let fail=true;const ui=setup('rsi.js',{respond:(url,fixtures)=>fail?Error('offline'):fixtures[url]});
  await ui.run('initRsi(fixtureCallbacks)');ui.navigation.go('rsi/experiments');await flush();
  assert.equal(ui.document.querySelector('#rsi-save').disabled,true);
  fail=false;ui.navigation.go('rsi');ui.navigation.go('rsi/experiments');await flush();
  assert.equal(ui.document.querySelector('#rsi-save').disabled,false);
  assert.equal(ui.errors.length,1);assert.equal(ui.calls.length,10);
});
test('HarnessPAI hidden initialization defers catalog and schema; rapid/repeat entry deduplicates',async()=>{
  const ui=setup('harnesspai.js');ui.run('initHarnessPAI(fixtureCallbacks)');await flush();
  assert.equal(ui.calls.length,0);
  ui.run('renderHarnessPAI(fixtureCallbacks.getState())');await flush();assert.equal(ui.calls.length,0);
  ui.navigation.go('rsi');await flush();assert.equal(ui.calls.length,0);
  ui.navigation.go('rsi/experiments');ui.navigation.go('rsi');ui.navigation.go('rsi/experiments');await flush();
  assert.equal(ui.calls.length,2);assert.deepEqual(ui.errors,[]);
  assert.equal(ui.document.querySelector('#hp-start').disabled,false);
  ui.document.querySelector('#hp-source').value='draft must survive';
  ui.navigation.go('rsi');ui.navigation.go('rsi/experiments');await flush();
  assert.equal(ui.calls.length,2);assert.equal(ui.document.querySelector('#hp-source').value,'draft must survive');
});
test('HarnessPAI active hidden jobs retain stop and evidence while catalog hydrates',async()=>{
  const state={ready:true,harnesspai:{active:true,status:'running',run_id:'active',rows:[{seed:42,success:false,message:'native evidence'}]}};
  const ui=setup('harnesspai.js',{state});ui.run('initHarnessPAI(fixtureCallbacks)');ui.run('renderHarnessPAI(fixtureCallbacks.getState())');await flush();
  assert.equal(ui.calls.length,2);assert.deepEqual(ui.errors,[]);
  assert.equal(ui.document.querySelector('#hp-stop').disabled,false);
  assert.match(ui.document.querySelector('#hp-results').textContent,/native evidence/);
  const evidence=ui.document.querySelector('#hp-results').firstElementChild;
  ui.run('renderHarnessPAI(fixtureCallbacks.getState())');
  assert.equal(ui.document.querySelector('#hp-results').firstElementChild,evidence);
});
test('HarnessPAI reconnect refresh waits for panel demand and retries schema failure on entry',async()=>{
  let fail=true;const ui=setup('harnesspai.js',{respond:(url,fixtures)=>url==='/openapi.json'&&fail?Error('schema offline'):fixtures[url]});
  ui.run('initHarnessPAI(fixtureCallbacks)');ui.navigation.go('rsi/experiments');await flush();assert.equal(ui.calls.length,2);
  fail=false;ui.navigation.go('rsi');ui.navigation.go('rsi/experiments');await flush();assert.equal(ui.calls.length,4);
  ui.navigation.go('rsi');
  ui.run('info.startup_pending=true;renderHarnessPAI(fixtureCallbacks.getState())');await flush();assert.equal(ui.calls.length,4);
  ui.navigation.go('rsi/experiments');await flush();assert.equal(ui.calls.length,6);
  assert.equal(ui.document.querySelector('#hp-start').disabled,false);
});
test('HarnessPAI already visible mount loads immediately',async()=>{
  const ui=setup('harnesspai.js',{visible:true});ui.run('initHarnessPAI(fixtureCallbacks)');await flush();
  assert.equal(ui.calls.length,2);assert.deepEqual(ui.errors,[]);
});

test('Lab/manual deep links leave RSI inactive and continue to use existing navigation',async()=>{
  const ui=setup('rsi.js',{initialHash:'#lab'});
  await ui.run('initRsi(fixtureCallbacks)');
  assert.equal(ui.navigation.current().page,'lab');assert.equal(ui.calls.length,0);
  ui.navigation.restoreHash('#manual');
  assert.equal(ui.navigation.current().page,'manual');assert.equal(ui.calls.length,0);
  ui.click('[data-page="rsi"]');await flush();
  assert.equal(ui.navigation.location.hash,'#/rsi');assert.equal(ui.calls.length,0);
  ui.navigation.go('rsi/experiments');await flush();
  assert.equal(ui.navigation.location.hash,'#/rsi/experiments');assert.equal(ui.calls.length,5);
});
test('BEHAVIOR keeps its existing lazy provider activation without mount requests',async()=>{
  const ui=setup('behavior.js',{respond:()=>({readiness:{ready:false},state:{},tasks:[],history:[]})});
  const root=ui.document.createElement('section');root.id='benchmarks-view';root.hidden=true;ui.document.body.append(root);
  ui.run('initBehavior(fixtureCallbacks)');ui.run('renderBehavior({ready:true})');await flush();
  assert.equal(ui.calls.length,0);
  const provider=ui.document.querySelector('#benchmark-provider');provider.value='behavior';provider.onchange();await flush();
  assert.equal(ui.calls.length,1);assert.equal(ui.calls[0].url,'/api/benchmarks/behavior');
});

test('RSI historical hidden jobs do not fetch archives before entry; reconnect retries a failed active load',async()=>{
  let fail=true;
  const ui=setup('rsi.js',{state:{ready:true,experiment:{run_id:'old',status:'complete'}},respond:(url,fixtures)=>fail?Error('offline'):fixtures[url]});
  await ui.run('initRsi(fixtureCallbacks)');ui.run('renderRsi(fixtureCallbacks.getState())');await flush();assert.equal(ui.calls.length,0);
  ui.state.experiment={active:true,run_id:'new',status:'running'};
  ui.run('renderRsi(fixtureCallbacks.getState())');await flush();assert.equal(ui.calls.length,5);
  ui.run('renderRsi(fixtureCallbacks.getState())');await flush();assert.equal(ui.calls.length,5);
  ui.state.ready=false;ui.run('renderRsi(fixtureCallbacks.getState())');await flush();assert.equal(ui.calls.length,5);
  fail=false;ui.state.ready=true;ui.run('renderRsi(fixtureCallbacks.getState())');await flush();assert.equal(ui.calls.length,10);
  assert.equal(ui.document.querySelector('#rsi-experiment-stop').disabled,false);
  assert.equal(ui.errors.length,1);
});

test('benchmark first catalog wait is explicit and indeterminate without waking a hidden panel',async()=>{
 let release;const gate=new Promise(resolve=>release=resolve);
 const ui=setup('benchmarks.js',{respond:async(url,fixtures)=>{await gate;return fixtures[url];}});
 ui.run('initBenchmarks(fixtureCallbacks)');assert.equal(ui.calls.length,0);
 ui.click('[data-page="benchmarks"]');ui.click('[data-page="benchmarks"]');
 assert.equal(ui.calls.length,1);
 assert.match(ui.run('nodes.refresh.textContent'),/正在读取/);
 assert.match(ui.run('nodes.startReason.textContent'),/完成时间未知/);
 assert.equal(ui.run('nodes.root.getAttribute("aria-busy")'),'true');
 release();await flush();
 assert.equal(ui.run('nodes.refresh.textContent'),'刷新目录与状态');
 assert.equal(ui.run('nodes.root.getAttribute("aria-busy")'),'false');
 assert.equal(ui.run('nodes.start.disabled'),true);
});
