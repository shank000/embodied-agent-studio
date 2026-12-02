import test from 'node:test';
import assert from 'node:assert/strict';
import {parseHTML} from 'linkedom';
import {createMainViewer} from '../src/main_viewer.js';
const CAPABILITY={version:1,fps:true,max_kbps:true};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const deferred=()=>{let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};};
const jpeg=()=>({ok:true,headers:new Headers({'Content-Type':'image/jpeg'}),blob:async()=>new Blob(['jpeg-fixture'])});
function fixture(fetchFrame=async()=>jpeg(),decode=async()=>{},options={}){
  const {document,window}=parseHTML('<div><img id="sim-frame"></div>');const frame=document.querySelector('img');
  const states=[],calls=[],revoked=[];let number=0;
  const viewer=createMainViewer({frame,onStatus:state=>states.push(state),fetchFrame:(...args)=>{calls.push(args);return fetchFrame(...args);},decode,
    ...options,urls:{createObjectURL:()=>`blob:fixture-${++number}`,revokeObjectURL:url=>revoked.push(url)}});
  // LinkeDOM has no image loader. Model the actual poster element's load
  // separately from pre-decoding a Blob, including its native dimensions.
  const poster=document.querySelector('#sim-poster');
  Object.defineProperty(poster,'src',{configurable:true,get(){return this.getAttribute('src')||'';},set(url){
    this.setAttribute('src',url);Object.assign(this,{complete:false,naturalWidth:0,naturalHeight:0});
    const onload=this.onload;queueMicrotask(()=>{if(this.getAttribute('src')!==url)return;Object.assign(this,{complete:true,naturalWidth:960,naturalHeight:640});onload?.();});
  }});
  const state={preview_delivery:CAPABILITY,ready:true,paused:true,session_id:'a',backend:{engine_id:'mujoco'},model:'panda',generation:1};
  return {viewer,frame,document,window,calls,states,revoked,state};
}

import {previewDeliveryProfile,supportsPreviewDelivery} from '../src/video_delivery.js';
async function visibilityFixture(options={}){
  const {readFileSync}=await import('node:fs'),{default:vm}=await import('node:vm');
  const f=fixture(options.fetchFrame,options.decode,{...options,reconnectMs:5});let hidden=false;
  Object.defineProperty(f.document,'hidden',{get:()=>hidden,configurable:true});
  const context={document:f.document,mainViewer:f.viewer,connected:true,state:f.state};
  const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
  vm.runInNewContext(source.slice(source.indexOf('function syncMainViewerVisibility(){'),source.indexOf('const defaultViews=')),context);
  return {...f,context,visibility:value=>{hidden=value;f.document.dispatchEvent(new f.window.Event('visibilitychange'));}};
}

function network(values={}) { return Object.assign(new EventTarget(),values); }
function profile(frame) { const query=new URL(frame.src,'https://example.test').searchParams; return [Number(query.get('fps')),query.has('max_kbps')?Number(query.get('max_kbps')):null]; }

test('network hints select bounded profiles and invalid hints use safe defaults',()=>{
  assert.deepEqual(previewDeliveryProfile(),{fps:30,maxKbps:null});
  for(const input of [{downlink:NaN},{downlink:Infinity},{downlink:-1},{downlink:0},{effectiveType:'unknown'}])
    assert.deepEqual(previewDeliveryProfile(input,CAPABILITY),{fps:30,maxKbps:null});
  for(const input of [{saveData:true},{effectiveType:'3g'},{downlink:.3},{downlink:1.9}])
    assert.deepEqual(previewDeliveryProfile(input,CAPABILITY),{fps:3,maxKbps:512});
  for(const effectiveType of ['2g','slow-2g'])
    assert.deepEqual(previewDeliveryProfile({effectiveType,saveData:true},CAPABILITY),{fps:1,maxKbps:128});
});

test('network changes restart once per profile change; proof JPEG stays native',async()=>{
  const connection=network(),f=fixture(undefined,undefined,{connection});f.viewer.update(f.state);await tick();
  try {
    assert.deepEqual(profile(f.frame),[30,null]);const original=f.frame.src;
    connection.dispatchEvent(new Event('change'));assert.equal(f.frame.src,original);assert.equal(f.calls.length,1);
    connection.saveData=true;connection.dispatchEvent(new Event('change'));await tick();
    assert.deepEqual(profile(f.frame),[3,512]);assert.notEqual(f.frame.src,original);assert.equal(f.calls.length,2);
    for(let i=0;i<10;i++)connection.dispatchEvent(new Event('change'));assert.equal(f.calls.length,2);
    assert.ok(f.calls.every(([url,options])=>url==='/api/frame.jpg'&&!options.method));
  } finally {f.viewer.dispose();}
});

test('hidden network changes never fetch; visible resumes latest generation and profile once',async()=>{
  const connection=network(),f=await visibilityFixture({connection});
  try {
    f.viewer.update(f.state);await tick();const oldLoad=f.frame.onload;
    f.visibility(true);connection.effectiveType='2g';connection.dispatchEvent(new Event('change'));
    f.context.state={...f.state,generation:2};f.viewer.update(f.context.state);f.viewer.retry();
    assert.equal(f.calls.length,1);assert.equal(f.frame.hasAttribute('src'),false);
    f.visibility(false);await tick();assert.deepEqual(profile(f.frame),[1,128]);assert.equal(f.calls.length,2);
    Object.assign(f.frame,{naturalWidth:640,naturalHeight:480});oldLoad();assert.notEqual(f.viewer.status().mode,'live');
    f.frame.onload();assert.equal(f.viewer.status().mode,'live');
    f.visibility(false);f.viewer.update(f.context.state);assert.equal(f.calls.length,2);
    assert.equal(f.context.state.paused,true);
  } finally {f.viewer.dispose();}
});

test('network restart invalidates stale snapshot and old load/error callbacks',async()=>{
  const pending=deferred(),connection=network();let number=0;
  const f=fixture(async()=>++number===1?pending.promise:jpeg(),undefined,{connection,reconnectMs:5});
  try {
    f.viewer.update(f.state);const signal=f.calls[0][1].signal,oldLoad=f.frame.onload,oldError=f.frame.onerror;
    connection.saveData=true;connection.dispatchEvent(new Event('change'));await tick();
    assert.equal(signal.aborted,true);const src=f.frame.src,poster=f.document.querySelector('#sim-poster').src;
    pending.resolve(jpeg());Object.assign(f.frame,{naturalWidth:640,naturalHeight:480});oldLoad();oldError();await new Promise(r=>setTimeout(r,15));
    assert.equal(f.frame.src,src);assert.equal(f.document.querySelector('#sim-poster').src,poster);
    assert.equal(f.calls.length,2);assert.notEqual(f.viewer.status().mode,'live');assert.ok(f.revoked.length);
  } finally {f.viewer.dispose();}
});

test('suspend and disposal detach network work and cannot resurrect stream',async()=>{
  const connection=network();let adds=0,removes=0;
  const add=connection.addEventListener.bind(connection),remove=connection.removeEventListener.bind(connection);
  connection.addEventListener=(...args)=>{adds++;add(...args);};
  connection.removeEventListener=(...args)=>{removes++;remove(...args);};
  const f=fixture(undefined,undefined,{connection});f.viewer.update(f.state);await tick();
  f.viewer.suspend();connection.saveData=true;connection.dispatchEvent(new Event('change'));
  assert.equal(f.calls.length,1);assert.equal(f.frame.hasAttribute('src'),false);
  f.viewer.dispose();connection.effectiveType='2g';connection.dispatchEvent(new Event('change'));
  f.viewer.update(f.state);f.viewer.retry();await tick();
  assert.equal(f.calls.length,1);assert.equal(f.frame.hasAttribute('src'),false);assert.equal(adds,1);assert.equal(removes,1);
});


test('delivery updates leave multi-camera observation sources and pause/step controls untouched',async()=>{
  const connection=network(),f=fixture(undefined,undefined,{connection});
  const cameras=f.document.createElement('div');cameras.id='camera-panel';
  cameras.innerHTML='<img data-camera="front" src="data:image/jpeg;base64,front"><img data-camera="wrist" src="data:image/jpeg;base64,wrist"><button id="pause">pause</button><button id="step">step</button>';
  f.document.documentElement.append(cameras);const before=cameras.innerHTML;
  let actions=0;for(const button of cameras.querySelectorAll('button'))button.addEventListener('click',()=>actions++);
  try {
    f.viewer.update(f.state);await tick();connection.saveData=true;connection.dispatchEvent(new Event('change'));await tick();
    f.viewer.suspend();f.viewer.update({...f.state,generation:2});await tick();
    assert.equal(cameras.innerHTML,before);assert.equal(actions,0);assert.equal(f.state.paused,true);
    assert.ok(f.calls.every(([url,o])=>url==='/api/frame.jpg'&&!o.method));
  }finally{f.viewer.dispose();}
});


test('accessible preview description distinguishes ceilings from actual simulation FPS',async()=>{
  const connection=network(),f=fixture(undefined,undefined,{connection});
  try {
    f.viewer.update(f.state);await tick();const title=f.frame.getAttribute('title');
    assert.match(title,/原始/);assert.match(title,/上限 30 帧\/秒、无额外码率上限/);
    assert.match(title,/实际预览帧率取决于网络和图像大小，与仿真 FPS 不同/);
    assert.equal(f.frame.getAttribute('aria-description'),title);
    connection.saveData=true;connection.dispatchEvent(new Event('change'));await tick();
    assert.match(f.frame.getAttribute('title'),/省流量/);assert.match(f.frame.getAttribute('title'),/3 帧\/秒、512 kbps/);
    connection.effectiveType='2g';connection.dispatchEvent(new Event('change'));await tick();
    assert.match(f.frame.getAttribute('aria-description'),/极低带宽/);
    assert.match(f.frame.getAttribute('title'),/1 帧\/秒、128 kbps/);
    assert.equal(f.state.paused,true);
  }finally{f.viewer.dispose();}
});


test('delivery labels append to camera gesture title and metadata has a separate stable contract',async()=>{
  const {document}=parseHTML('<div><img title="拖动旋转 / 滚轮缩放" aria-description="原生相机画面"></div>');
  const frame=document.querySelector('img'),connection=network();
  const viewer=createMainViewer({frame,connection,onStatus:()=>{},fetchFrame:async()=>jpeg(),decode:async()=>{},
    urls:{createObjectURL:()=> 'blob:label-test',revokeObjectURL:()=>{}}});
  const state={preview_delivery:CAPABILITY,ready:true,session_id:'labels',generation:1};
  try {
    viewer.update(state);await tick();
    assert.ok(frame.title.startsWith('拖动旋转 / 滚轮缩放\n'));
    assert.ok(frame.getAttribute('aria-description').startsWith('原生相机画面\n'));
    assert.deepEqual(viewer.deliveryStatus(),{profile:'normal',fpsCeiling:30,kbpsCeiling:null});
    assert.deepEqual(Object.keys(viewer.status()).sort(),['error','mode','visible']);
    const detached=viewer.deliveryStatus();detached.fpsCeiling=999;assert.equal(viewer.deliveryStatus().fpsCeiling,30);
    connection.saveData=true;connection.dispatchEvent(new Event('change'));await tick();
    assert.deepEqual(viewer.deliveryStatus(),{profile:'data-saving',fpsCeiling:3,kbpsCeiling:512});
    assert.equal(frame.title.split('拖动旋转 / 滚轮缩放').length,2);
    assert.equal(frame.title.split('主视图预览').length,2,'profile changes must not accumulate titles');
    viewer.suspend();assert.deepEqual(viewer.deliveryStatus(),{profile:'data-saving',fpsCeiling:3,kbpsCeiling:512});
  }finally{viewer.dispose();}
  assert.equal(frame.title,'拖动旋转 / 滚轮缩放');assert.equal(frame.getAttribute('aria-description'),'原生相机画面');
});


test('slow-link downgrade recovers to original default without a stale byte cap',async()=>{
  const connection=network(),f=fixture(undefined,undefined,{connection});
  try {
    f.viewer.update(f.state);await tick();assert.deepEqual(profile(f.frame),[30,null]);
    connection.effectiveType='3g';connection.downlink=.8;connection.dispatchEvent(new Event('change'));await tick();
    assert.deepEqual(profile(f.frame),[3,512]);const oldLoad=f.frame.onload,oldError=f.frame.onerror;
    connection.effectiveType='4g';connection.downlink=10;connection.saveData=false;connection.dispatchEvent(new Event('change'));await tick();
    const resumed=f.frame.src;assert.deepEqual(profile(f.frame),[30,null]);assert.equal(f.calls.length,3);
    assert.equal(new URL(resumed,'https://example.test').searchParams.has('max_kbps'),false);
    assert.deepEqual(f.viewer.deliveryStatus(),{profile:'normal',fpsCeiling:30,kbpsCeiling:null});
    assert.match(f.frame.title,/原始/);assert.match(f.frame.title,/无额外码率上限/);
    Object.assign(f.frame,{naturalWidth:640,naturalHeight:480});oldLoad();oldError();await tick();
    assert.equal(f.frame.src,resumed);assert.notEqual(f.viewer.status().mode,'live');
    connection.dispatchEvent(new Event('change'));assert.equal(f.calls.length,3);
  }finally{f.viewer.dispose();}
});


test('only an explicit supported capability enables slow-network profiles',()=>{
  const invalid=[undefined,null,{},true,'v1',{version:1},{version:'1',fps:true,max_kbps:true},
    {version:2,fps:true,max_kbps:true},{version:1,fps:true,max_kbps:'true'},
    {version:1,fps:1,max_kbps:true},{version:1,fps:true,max_kbps:false}];
  for(const capability of invalid){
    assert.equal(supportsPreviewDelivery(capability),false);
    for(const connection of [{saveData:true},{effectiveType:'2g'},{downlink:.2}])
      assert.deepEqual(previewDeliveryProfile(connection,capability),{fps:30,maxKbps:null});
  }
  assert.equal(supportsPreviewDelivery(CAPABILITY),true);
  assert.deepEqual(previewDeliveryProfile({saveData:true},CAPABILITY),{fps:3,maxKbps:512});
  assert.deepEqual(previewDeliveryProfile({effectiveType:'2g'},CAPABILITY),{fps:1,maxKbps:128});
  assert.deepEqual(previewDeliveryProfile(undefined,CAPABILITY),{fps:30,maxKbps:null});
});

test('legacy state never claims a byte ceiling or treats source policy identity as a version',async()=>{
  const connection=network({saveData:true}),f=fixture(undefined,undefined,{connection});
  const legacy={...f.state,preview_delivery:undefined,source_policy_identity:'newest-source-pin'};
  try {
    f.viewer.update(legacy);await tick();assert.deepEqual(profile(f.frame),[30,null]);
    assert.deepEqual(f.viewer.deliveryStatus(),{profile:'normal',fpsCeiling:30,kbpsCeiling:null});
    assert.match(f.frame.title,/后端未声明预览限流能力/);assert.doesNotMatch(f.frame.title,/512 kbps|128 kbps|省流量/);
    assert.equal(new URL(f.frame.src,'https://example.test').searchParams.has('max_kbps'),false);
    connection.effectiveType='2g';connection.dispatchEvent(new Event('change'));await tick();
    assert.deepEqual(profile(f.frame),[30,null]);assert.equal(f.calls.length,1);
  }finally{f.viewer.dispose();}
});

test('capability discovery and removal reconfigure once without stale advertised limits',async()=>{
  const connection=network({saveData:true}),f=fixture(undefined,undefined,{connection});
  const legacy={...f.state,preview_delivery:undefined};
  try {
    f.viewer.update(legacy);await tick();assert.deepEqual(profile(f.frame),[30,null]);
    f.viewer.update(f.state);await tick();assert.deepEqual(profile(f.frame),[3,512]);assert.equal(f.calls.length,2);
    assert.doesNotMatch(f.frame.title,/后端未声明/);const oldLoad=f.frame.onload,oldError=f.frame.onerror;
    for(let i=0;i<5;i++)f.viewer.update({...f.state,preview_delivery:{...CAPABILITY}});
    assert.equal(f.calls.length,2);
    f.viewer.update(legacy);await tick();const src=f.frame.src;
    assert.deepEqual(profile(f.frame),[30,null]);assert.equal(f.calls.length,3);
    assert.match(f.frame.title,/后端未声明/);assert.doesNotMatch(f.frame.title,/512 kbps/);
    Object.assign(f.frame,{naturalWidth:640,naturalHeight:480});oldLoad();oldError();await tick();
    assert.equal(f.frame.src,src);assert.notEqual(f.viewer.status().mode,'live');
    assert.deepEqual(f.viewer.deliveryStatus(),{profile:'normal',fpsCeiling:30,kbpsCeiling:null});
  }finally{f.viewer.dispose();}
});

test('hidden capability loss clears unsupported labels without fetching and resumes legacy safely',async()=>{
  const connection=network({saveData:true}),f=await visibilityFixture({connection});
  try {
    f.viewer.update(f.state);await tick();assert.deepEqual(profile(f.frame),[3,512]);
    f.visibility(true);f.context.state={...f.state,preview_delivery:undefined,generation:2};f.viewer.update(f.context.state);
    assert.equal(f.calls.length,1);assert.equal(f.frame.hasAttribute('src'),false);
    assert.deepEqual(f.viewer.deliveryStatus(),{profile:'normal',fpsCeiling:30,kbpsCeiling:null});
    assert.match(f.frame.title,/后端未声明/);assert.doesNotMatch(f.frame.title,/512 kbps/);
    f.visibility(false);await tick();assert.equal(f.calls.length,2);assert.deepEqual(profile(f.frame),[30,null]);
  }finally{f.viewer.dispose();}
});
