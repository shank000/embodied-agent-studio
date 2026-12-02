import {cameraDisplayLabel} from '../src/camera_labels.js';
import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {parseHTML} from 'linkedom';
import {createStatePoller,setConnectionPhase,workspaceFetch} from '../src/connection_state.js';

const ready={ready:true,session_id:'owned-session',time:.202,paused:true};
const ok=value=>({ok:true,status:200,json:async()=>value});
const denied=status=>({ok:false,status,json:async()=>({detail:'fixture permission '+status})});
function harness(sequence,options={}){
  const events=[],reads=[],delays=[];let timer=null,hidden=false,tick=0;
  const poller=createStatePoller({
    read:async init=>{reads.push(init);const item=sequence.shift();if(item instanceof Error)throw item;return item;},
    timeoutSignal:ms=>{assert.equal(ms,10000);return new AbortController().signal;},
    onState:value=>events.push({kind:'state',value}),
    onUnavailable:value=>events.push({kind:'unavailable',...value}),
    onRenderError:value=>events.push({kind:'render',...value}),
    clock:()=>++tick,hidden:()=>hidden,
    schedule:(fn,delay)=>{delays.push(delay);timer=fn;return fn;},unschedule:()=>{timer=null;},...options,
  });
  return {poller,events,reads,delays,setHidden:value=>{hidden=value;},fire:()=>{const fn=timer;timer=null;fn?.();}};
}

test('one timeout recovers through a read-only scheduled GET',async()=>{
  const latest={...ready,time:.204};
  const h=harness([ok(ready),new DOMException('signal timed out','TimeoutError'),ok(latest)]);
  await h.poller.start();await h.poller.poll();
  assert.equal(h.events.at(-1).phase,'timeout');assert.equal(h.events.at(-1).failures,1);
  assert.equal(h.poller.status().phase,'timeout');
  assert.equal(h.events[0].value,ready);assert.equal(ready.time,.202);assert.equal(ready.ready,true);
  assert.equal(h.delays.at(-1),15000);
  h.fire();await h.poller.poll();assert.equal(h.events.at(-1).value,latest);
  assert.equal(h.poller.status().phase,'confirmed');assert.equal(h.poller.status().failures,0);
});

test('three consecutive failures expose persistent connection error without fabricating new state',async()=>{
  const h=harness([ok(ready),new Error('first'),new Error('second'),new Error('third')]);
  for(let i=0;i<4;i++)await h.poller.poll();
  assert.deepEqual(h.events.map(x=>x.phase||x.kind),['state','uncertain','uncertain','offline']);
  assert.equal(h.events.at(-1).error,'third');assert.equal(h.events.filter(x=>x.kind==='state').length,1);
});

for(const [status,phase] of [[401,'unauthorized'],[403,'forbidden']])test(`HTTP ${status} is an immediate distinct permission state`,async()=>{
  const h=harness([ok(ready),denied(status)]);
  await h.poller.poll();await h.poller.poll();
  assert.equal(h.events.at(-1).phase,phase);assert.equal(h.events.at(-1).status,status);
  assert.equal(h.events.at(-1).error,`fixture permission ${status}`);
});

test('a renderer exception is not counted as a failed state read and later render recovers',async()=>{
  let first=true;
  const h=harness([ok(ready),ok(ready)],{onState:()=>{if(first){first=false;throw new Error('fixture render failure');}}});
  await h.poller.poll();assert.equal(h.events.at(-1).kind,'render');
  assert.equal(h.events.at(-1).error,'fixture render failure');assert.equal(h.poller.status().failures,0);
  assert.equal(h.events.some(x=>x.kind==='unavailable'),false);
  await h.poller.poll();assert.equal(h.poller.status().phase,'confirmed');
});

test('single flight shares a pending read across manual refreshes and scheduled polling',async()=>{
  let resolve,calls=0;
  const h=harness([],{read:()=>{calls++;return new Promise(r=>{resolve=r;});}});
  const first=h.poller.start();assert.equal(h.poller.poll(),first);assert.equal(h.poller.poll(),first);
  assert.equal(calls,1);assert.equal(h.delays.length,0);
  resolve(ok(ready));await first;assert.deepEqual(h.delays,[5000]);h.poller.stop();
});

test('polls wait five seconds after settlement, hidden pages fifteen, and navigation can resume',async()=>{
  const h=harness([ok(ready),ok(ready),ok(ready)]);
  await h.poller.start();assert.equal(h.delays.at(-1),5000);
  h.setHidden(true);h.fire();await h.poller.poll();assert.equal(h.delays.at(-1),15000);
  h.poller.stop();const before=h.reads.length;h.fire();assert.equal(h.reads.length,before);
  h.setHidden(false);await h.poller.start();assert.equal(h.reads.length,before+1);h.poller.stop();
});

test('unready HTTP200 preserves true initialization failure rather than a transport diagnosis',async()=>{
  const state={ready:false,error:'fixture native loading error'};
  const h=harness([ok(state)]);await h.poller.poll();
  assert.deepEqual(h.events,[{kind:'state',value:state}]);assert.equal(h.poller.status().phase,'confirmed');
});

test('write interlock blocks every mutation until confirmed, allows explicit stops and never retries',async t=>{
  const calls=[];t.mock.method(globalThis,'fetch',async(...args)=>{calls.push(args);return ok({});});
  try{
    for(const phase of ['initial','uncertain','offline','timeout','unauthorized','forbidden','render_error']){
      setConnectionPhase(phase);
      for(const path of ['/api/command','/api/simulators/select','/api/agent/start','/api/harnesspai/validate','/api/repair/apply','/api/runs/name']){
        assert.throws(()=>workspaceFetch(path,{method:'POST',body:'{"action":"step"}'}));
      }
    }
    assert.equal(calls.length,0);
    for(const path of ['/api/agent/stop','/api/policy/stop','/api/research/experiments/stop','/api/harnesspai/stop']){
      await workspaceFetch(path,{method:'POST',body:'{}'});
    }
    await workspaceFetch('/api/command',{method:'POST',body:'{"action":"stop"}'});
    assert.equal(calls.length,5);
    await workspaceFetch('/api/state');assert.equal(calls.length,6);
    setConnectionPhase('confirmed');await workspaceFetch('/api/command',{method:'POST',body:'{"action":"step"}'});
    assert.equal(calls.length,7);
  }finally{setConnectionPhase('confirmed');}
});

test('all workbench mutation request helpers use the interlock; identity heartbeat remains independent',()=>{
  for(const file of ['main','simulation_request','research','rsi','harnesspai','repair','benchmarks','behavior','experiment_costs']){
    const source=readFileSync(new URL(`../src/${file}.js`,import.meta.url),'utf8');
    assert.match(source,/import \{workspaceFetch as fetch(?:,|\})/);
  }
  assert.doesNotMatch(readFileSync(new URL('../src/workspace_session.js',import.meta.url),'utf8'),/workspaceFetch/);
});

const observed={...ready,model:'panda',backend:{engine_id:'mujoco',action_mode:'native'},
  agent:{status:'idle',message:'',round:1,action:null,observation_time:.2,observation_id:7,observation_robot:'panda',observation_cameras:['front','side','wrist']}};

function presentation(responses,{renderFailure=false,withCameraViewer=true,mainFrameVisible=true}={}){
  const {document,window}=parseHTML(readFileSync(new URL('../index.html',import.meta.url),'utf8'));
  assert.equal(document.querySelector('#camera-grid'),null,'the real index uses a class, not a camera-grid ID');
  assert.equal(document.querySelectorAll('.camera-grid img').length,3);
  const locks=[],suspends=[],updates=[],renders=[];
  const viewerNotice=document.createElement('div'),viewerReason=document.createElement('span'),viewerRetry=document.createElement('button');
  const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
  const start=source.indexOf("let pollPromise=null,lastPollAt=0,lastPollError='';");
  const body=source.slice(start,source.indexOf("document.querySelectorAll('[data-model]')",start));
  const cameras=source.slice(source.indexOf('const cameraLabels='),source.indexOf('const environmentBudget='));
  const agent=source.slice(source.indexOf('function renderAgent(){'),source.indexOf('function disconnected('));
  const scope=vm.createContext({cameraDisplayLabel,createStatePoller,setConnectionPhase,document,$:selector=>document.querySelector(selector),
    MutationObserver:window.MutationObserver,ResizeObserver:class{observe(){}},
    viewerNotice,viewerReason,viewerRetry,isSimulationLoading:()=>false,renderLoadingProgress(){},
    renderResearch:s=>locks.push(s),renderRsi(){},renderHarnessPAI(){},renderMultiarm(){},renderEnvironment(){},renderSimulator(){},renderBenchmarks(){},renderBehavior(){},
    agentContractText:()=>'',renderAutonomyActivity(){},renderRunTimer(){},renderRunVideo(){},renderRoundTimeline(){},
    enableControls(){},mainViewer:{status:()=>({visible:mainFrameVisible,mode:mainFrameVisible?'cached':'error'}),suspend:options=>suspends.push(options),update:s=>updates.push(s)},
    renderState:()=>{if(renderFailure)throw new Error('fixture view renderer');scope.renderAgent();renders.push(true);document.querySelector('#fps').textContent='30 FPS';},
    fetch:async()=>{const next=responses.shift();if(next instanceof Error)throw next;return next;},
  });
  vm.runInContext('let state=null,connected=false,busy=false,lastObservation=-1,agentConfig=null;'+cameras+agent+body,scope);
  let dialog;const closeEvents=[];
  if(withCameraViewer){
    const viewer=readFileSync(new URL('../src/camera_viewer.js',import.meta.url),'utf8').replace(/^import .*;\s*$/gm,'').replace(/\bexport /g,'');
    vm.runInContext(viewer+'\ninitCameraViewer();',scope);
    dialog=document.querySelector('#camera-viewer');
    // LinkeDOM has no native dialog methods. Keep close events deferred so a
    // delayed browser event cannot hide a missing synchronous privacy cleanup.
    Object.defineProperty(dialog,'open',{get(){return this.hasAttribute('open');}});
    dialog.showModal=()=>dialog.setAttribute('open','');
    dialog.close=()=>{if(dialog.open){dialog.removeAttribute('open');closeEvents.push(()=>dialog.dispatchEvent(new window.Event('close')));}};
  }
  const images=()=>[...document.querySelectorAll('.camera-grid img')];
  function openCamera(name='side'){
    const thumbnail=images().find(img=>img.dataset.camera===name);
    assert.ok(thumbnail,'camera must come from the actual observation renderer');
    Object.assign(thumbnail,{complete:true,naturalWidth:640,naturalHeight:480});
    thumbnail.dispatchEvent(new window.Event('load',{bubbles:true}));
    thumbnail.parentElement.dispatchEvent(new window.Event('click',{bubbles:true}));
    assert.equal(dialog.open,true);
    const preview=dialog.querySelector('.camera-viewer-stage img');
    Object.assign(preview,{naturalWidth:640,naturalHeight:480});preview.dispatchEvent(new window.Event('load'));
    assert.equal(preview.hidden,false);assert.equal(preview.getAttribute('src'),thumbnail.getAttribute('src'));
    return preview;
  }
  return {document,scope,locks,suspends,updates,renders,viewerReason,dialog,images,openCamera,
    flushCloseEvents:()=>{for(const fire of closeEvents.splice(0))fire();},
    failRendering:()=>{renderFailure=true;},poll:()=>scope.pollState()};
}

test('actual main state handler preserves last response and images on timeout, clears stale FPS, then restores',async()=>{
  const h=presentation([ok(observed),new DOMException('signal timed out','TimeoutError'),ok({...observed,time:.204})]);
  try{
    await h.poll();const preview=h.openCamera(),sources=h.images().map(img=>img.getAttribute('src')),previewSource=preview.getAttribute('src');await h.poll();
    assert.equal(h.suspends.length,0);assert.equal(vm.runInContext('state.time',h.scope),.202);
    assert.equal(vm.runInContext('state.ready',h.scope),true);assert.equal(vm.runInContext('connected',h.scope),false);
    assert.deepEqual(h.images().map(img=>img.getAttribute('src')),sources);
    assert.equal(h.dialog.open,true);assert.equal(preview.getAttribute('src'),previewSource);
    assert.match(h.document.querySelector('#connection').textContent,/状态读取超时，正在重新确认/);
    assert.equal(h.document.querySelector('#fps').textContent,'— FPS');assert.equal(h.locks.at(-1).ready,false);
    assert.match(h.viewerReason.textContent,/状态读取超过 10 秒/);assert.doesNotMatch(h.viewerReason.textContent,/signal timed out/);
    await h.poll();assert.equal(vm.runInContext('connected',h.scope),true);
    assert.equal(vm.runInContext('state.time',h.scope),.204);assert.equal(h.document.querySelector('#fps').textContent,'30 FPS');
    assert.equal(h.document.querySelector('#fps').title,'');
  }finally{setConnectionPhase('confirmed');}
});

for(const status of [401,403])for(const sourceName of ['agent','policy'])test(`HTTP ${status} clears real ${sourceName} thumbnails and open dialog, then reloads the identical observation`,async()=>{
  const state=sourceName==='policy'?{...observed,policy:{...observed.agent,active:true}}:observed;
  const h=presentation([ok(state),denied(status),ok(state)]);
  try{
    await h.poll();const thumbnails=h.images(),sources=thumbnails.map(img=>img.getAttribute('src')),preview=h.openCamera();
    assert.deepEqual(sources,['front','side','wrist'].map(name=>`/api/${sourceName}/camera/${name}?observation=7`));
    await h.poll();
    assert.equal(h.suspends.length,1);assert.equal(h.suspends[0].forget,true);
    for(const img of [...thumbnails,...h.dialog.querySelectorAll('img')]){
      assert.equal(img.getAttribute('src'),null,'all private image URLs must be removed before the deferred close event');assert.equal(img.hidden,true);
    }
    assert.equal(h.dialog.open,false);h.flushCloseEvents();
    assert.match(h.document.querySelector('#connection').textContent,status===401?/登录已失效/:/无访问权限/);
    assert.equal(h.document.querySelector('#scene-error button').textContent,status===401?'重新登录':'重新连接');
    await h.poll();
    assert.equal(vm.runInContext('connected',h.scope),true);
    assert.deepEqual(h.images(),thumbnails,'recovery reuses the existing real camera nodes');
    assert.deepEqual(h.images().map(img=>img.getAttribute('src')),sources,'same observation_id must reload after authentication recovers');
    assert.ok(h.images().every(img=>!img.hidden));
    assert.equal(h.dialog.open,false);assert.equal(preview.getAttribute('src'),null);
    h.openCamera('front');
  }finally{setConnectionPhase('confirmed');}
});

test('permission cleanup is synchronous before camera observers or the native dialog close event',async()=>{
  const h=presentation([ok(observed)]);
  try{
    await h.poll();h.openCamera();
    vm.runInContext("connectionUnconfirmed({phase:'unauthorized',error:'fixture expired session',lastConfirmedAt:1})",h.scope);
    assert.equal(h.document.querySelectorAll('.camera-grid img[src], #camera-viewer img[src]').length,0);
    assert.equal(h.dialog.open,false);
    h.flushCloseEvents();
  }finally{setConnectionPhase('confirmed');}
});

test('initial permission failure without a camera dialog recovers on the first valid observation',async()=>{
  const h=presentation([denied(403),ok(observed)],{withCameraViewer:false});
  try{
    await h.poll();assert.equal(h.document.querySelector('#camera-viewer'),null);
    assert.ok(h.images().every(img=>img.hidden&&!img.hasAttribute('src')));
    assert.match(h.document.querySelector('#connection').textContent,/无访问权限/);
    await h.poll();assert.ok(h.images().every(img=>!img.hidden&&img.hasAttribute('src')));
  }finally{setConnectionPhase('confirmed');}
});

test('actual main rendering failure keeps received state and reports UI failure without suspending images',async()=>{
  const h=presentation([ok(observed),ok(observed)]);
  try{
    await h.poll();const preview=h.openCamera(),source=preview.getAttribute('src');h.failRendering();
    await h.poll();assert.equal(h.suspends.length,0);assert.equal(h.updates.length,2);
    assert.equal(h.dialog.open,true);assert.equal(preview.getAttribute('src'),source);
    assert.ok(h.images().every(img=>!img.hidden&&img.hasAttribute('src')));
    assert.equal(vm.runInContext('state.time',h.scope),.202);
    assert.match(h.document.querySelector('#connection').textContent,/界面更新失败/);
    assert.match(h.viewerReason.textContent,/fixture view renderer/);
    assert.throws(()=>workspaceFetch('/api/command',{method:'POST',body:'{"action":"step"}'}),/操作未提交/);
  }finally{setConnectionPhase('confirmed');}
});

test('actual controls and handler retain one explicit stop while stale and busy, without allowing motion',async()=>{
  const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
  const body=source.slice(source.indexOf('function enableControls(){'),source.indexOf('const angular='));
  const nodes=new Map(),element=id=>{if(!nodes.has(id))nodes.set(id,{disabled:false});return nodes.get(id);};
  let release;const submitted=[];
  const scope=vm.createContext({$:element,document:{querySelectorAll:()=>[]},
    api:payload=>{submitted.push(payload);return new Promise(resolve=>{release=resolve;});},poll:async()=>{},toast(){},mainViewer:{update(){}}});
  vm.runInContext("let state={session_id:'owned',paused:true,agent:{active:true},backend:{capabilities:['stop','step','control']}},connected=false,busy=true,stopPending=false,agentConfig=null,catalogLoading=false,catalogSession='owned';"+body,scope);
  scope.enableControls();assert.equal(element('#step').disabled,true);assert.equal(element('#stop').disabled,false);assert.equal(element('#agent-stop').disabled,false);
  await scope.operate({action:'step'});assert.equal(submitted.length,0);
  const stopped=scope.operate({action:'stop'});assert.equal(element('#stop').disabled,true);
  await scope.operate({action:'stop'});assert.equal(submitted.length,1);
  release({ok:true});await stopped;assert.equal(element('#stop').disabled,false);assert.equal(submitted.length,1);
});

for(const visible of [true,false])test(`unconfirmed read uses actual frame availability (${visible}), never merely an existing session ID`,async()=>{
  const h=presentation([ok(observed),new Error('signal timed out')],{mainFrameVisible:visible});
  try{await h.poll();await h.poll();assert.equal(h.document.querySelector('#scene-error').hidden,visible);assert.equal(/保留最近画面/.test(h.viewerReason.textContent),visible);
    assert.equal(h.document.querySelector('#fps').textContent,'— FPS');assert.equal(h.locks.at(-1).ready,false);
  }finally{setConnectionPhase('confirmed');}
});


test('read-only timeout recovery backs off and keeps mutation lock until confirmed',async()=>{
  const timeouts=Array.from({length:4},()=>new DOMException('signal timed out','TimeoutError'));
  const h=harness([...timeouts,ok(ready)]);
  const original=globalThis.fetch;let writes=0;
  globalThis.fetch=async()=>{writes++;return ok({});};
  try{
    await h.poller.start();setConnectionPhase(h.poller.status().phase);
    assert.equal(h.delays.at(-1),15000);
    for(const expected of [30000,60000,60000]){
      assert.throws(()=>workspaceFetch('/api/command',{method:'POST',body:'{"action":"load"}'}),/状态尚未确认/);
      h.fire();await h.poller.poll();setConnectionPhase(h.poller.status().phase);
      assert.equal(h.delays.at(-1),expected);assert.equal(writes,0);
    }
    h.fire();await h.poller.poll();setConnectionPhase(h.poller.status().phase);
    assert.equal(h.poller.status().phase,'confirmed');assert.equal(h.delays.at(-1),5000);assert.equal(writes,0);
    h.poller.stop();const before=h.reads.length;h.fire();assert.equal(h.reads.length,before);
  }finally{globalThis.fetch=original;setConnectionPhase('confirmed');h.poller.stop();}
});
