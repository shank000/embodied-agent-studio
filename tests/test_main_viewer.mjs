import test from 'node:test';
import assert from 'node:assert/strict';
import {parseHTML} from 'linkedom';
import {createMainViewer} from '../src/main_viewer.js';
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
  const state={ready:true,paused:true,session_id:'a',backend:{engine_id:'mujoco'},model:'panda',generation:1};
  return {viewer,frame,document,window,calls,states,revoked,state};
}

test('leaving the workbench stops its hidden stream and resumes only when visible',async()=>{
  const f=fixture(),page=f.frame.parentElement;
  try{
    f.viewer.update(f.state);await tick();
    assert.ok(f.frame.hasAttribute('src'));
    const oldLoad=f.frame.onload,oldError=f.frame.onerror;
    page.hidden=true;f.viewer.update(f.state);
    const count=f.calls.length;
    assert.equal(f.frame.hasAttribute('src'),false);
    f.viewer.retry();oldLoad?.();oldError?.();
    for(let i=0;i<100;i++)f.viewer.update(f.state);
    await tick();assert.equal(f.calls.length,count);assert.equal(f.frame.hasAttribute('src'),false);
    page.hidden=false;f.viewer.update(f.state);await tick();
    assert.ok(f.frame.hasAttribute('src'));assert.equal(f.calls.length,count+1);
  }finally{f.viewer.dispose();}
});

test('opening another page never starts an invisible workbench stream',async()=>{
  const f=fixture();
  try{f.frame.parentElement.hidden=true;f.viewer.update(f.state);await tick();assert.equal(f.calls.length,0);assert.equal(f.frame.hasAttribute('src'),false);}
  finally{f.viewer.dispose();}
});

test('ready without a decoded image stays pending; paused first frame uses cached JPEG without advancing physics',async()=>{
  const decoded=deferred(),f=fixture(undefined,()=>decoded.promise);f.viewer.update(f.state);await tick();
  assert.equal(f.states.at(-1).visible,false);assert.equal(f.states.at(-1).mode,'loading');
  assert.match(f.frame.src,/^\/api\/stream\?session=/);assert.equal(f.calls.length,1);
  assert.equal(f.calls[0][0],'/api/frame.jpg');assert.equal(f.calls[0][1].method,undefined);assert.equal(f.calls[0][1].credentials,'same-origin');
  decoded.resolve();await tick();assert.equal(f.states.at(-1).mode,'cached');assert.equal(f.document.querySelector('#sim-poster').hidden,false);
  for(let n=0;n<10;n++)f.viewer.update(f.state);assert.equal(f.calls.length,1,'state polling never repeats image requests or simulation POSTs');
  f.frame.naturalWidth=960;f.frame.naturalHeight=640;f.frame.onload();assert.equal(f.states.at(-1).mode,'live');assert.equal(f.frame.style.opacity,'1');
  f.viewer.dispose();assert.deepEqual(f.revoked,['blob:fixture-1']);
});

test('stream failure retains the actual cached frame and explicit retry reopens only image endpoints',async()=>{
  const f=fixture();let moves=0;f.frame.addEventListener('pointerdown',()=>moves++);
  f.viewer.update(f.state);await tick();f.frame.naturalWidth=960;f.frame.naturalHeight=640;f.frame.onload();
  f.frame.onerror();await tick();assert.equal(f.states.at(-1).visible,true);assert.equal(f.states.at(-1).mode,'cached');assert.match(f.states.at(-1).error,/流未连接/);
  f.frame.dispatchEvent(new f.window.Event('pointerdown'));assert.equal(moves,1,'the original interactive frame node survives');
  f.viewer.retry();await tick();f.frame.onload();assert.equal(f.states.at(-1).error,'');
  assert.ok(f.calls.every(([url,options])=>url==='/api/frame.jpg'&&!options.method));f.viewer.dispose();
});

test('HTTP failures retain their real reason and never present backend ready as image ready',async()=>{
  const f=fixture(async()=>({ok:false,status:503,json:async()=>({detail:'native <failure> / renderer unavailable'})}));
  f.viewer.update(f.state);await tick();assert.equal(f.states.at(-1).visible,false);assert.equal(f.states.at(-1).mode,'error');
  assert.equal(f.states.at(-1).error,'主视图 HTTP 503：native <failure> / renderer unavailable');
  assert.equal(f.document.querySelector('#sim-poster').hasAttribute('src'),false);f.viewer.dispose();
});

test('a revoked identity clears even a previously decoded cached frame',async()=>{
  let authorised=true;const f=fixture(async()=>authorised?jpeg():{ok:false,status:401,json:async()=>({detail:'登录已失效'})});
  f.viewer.update(f.state);await tick();authorised=false;f.viewer.retry();await tick();
  assert.equal(f.states.at(-1).visible,false);assert.equal(f.document.querySelector('#sim-poster').hidden,true);assert.match(f.states.at(-1).error,/401/);f.viewer.dispose();
});

test('late frames from a previous scene cannot overwrite the new session or leak object URLs',async()=>{
  const first=deferred();let count=0;const f=fixture(async()=>++count===1?first.promise:jpeg());
  f.viewer.update(f.state);const oldSignal=f.calls[0][1].signal;
  f.viewer.update({...f.state,session_id:'b'});await tick();assert.equal(oldSignal.aborted,true);
  const displayed=f.document.querySelector('#sim-poster').src;first.resolve(jpeg());await tick();
  assert.equal(f.document.querySelector('#sim-poster').src,displayed);assert.ok(f.revoked.length>=1);
  f.viewer.suspend();assert.equal(f.frame.hasAttribute('src'),false);f.viewer.dispose();
});

test('invalid image responses cannot become a usable poster',async()=>{
  const f=fixture(async()=>({ok:true,headers:new Headers({'Content-Type':'text/html'}),blob:async()=>new Blob(['login'])}));
  f.viewer.update(f.state);await tick();assert.equal(f.states.at(-1).visible,false);assert.match(f.states.at(-1).error,/JPEG/);f.viewer.dispose();
});

test('image error reconnects automatically with one pending attempt and never repeats commands',async()=>{
  const f=fixture(undefined,undefined,{reconnectMs:5});f.viewer.update(f.state);await tick();
  const original=f.frame.src;f.frame.onerror();f.frame.onerror();await new Promise(resolve=>setTimeout(resolve,15));
  assert.notEqual(f.frame.src,original);assert.ok(f.calls.every(([url,options])=>url==='/api/frame.jpg'&&!options.method));
  assert.equal(f.states.at(-1).visible,true);f.viewer.dispose();
});

test('a pending MJPEG stream exposes a reconnect reason while the native cached JPEG stays visible',async()=>{
  const f=fixture(undefined,undefined,{streamWaitMs:5});f.viewer.update(f.state);await new Promise(resolve=>setTimeout(resolve,15));
  assert.equal(f.states.at(-1).visible,true);assert.equal(f.states.at(-1).mode,'cached');assert.match(f.states.at(-1).error,/尚未就绪/);
  f.frame.naturalWidth=960;f.frame.naturalHeight=640;f.frame.onload();assert.equal(f.states.at(-1).mode,'live');assert.equal(f.states.at(-1).error,'');f.viewer.dispose();
});

// Execute only the visibility listener in main.js against the real viewer module.
// No shell browser, state GET, physics call, model call or recording action.
async function visibilityFixture(options={}){
  const {readFileSync}=await import('node:fs'),{default:vm}=await import('node:vm');
  const f=fixture(options.fetchFrame,options.decode,{reconnectMs:5});let hidden=false;
  Object.defineProperty(f.document,'hidden',{get:()=>hidden,configurable:true});
  const context={document:f.document,mainViewer:f.viewer,connected:true,state:f.state};
  const source=readFileSync(new URL('../src/main.js',import.meta.url),'utf8');
  vm.runInNewContext(source.slice(source.indexOf('function syncMainViewerVisibility(){'),source.indexOf('const defaultViews=')),context);
  return {...f,context,visibility:value=>{hidden=value;f.document.dispatchEvent(new f.window.Event('visibilitychange'));}};
}

test('hidden tab closes MJPEG and ignores ready snapshots and retries; visible resumes the latest session once',async()=>{
  const f=await visibilityFixture(),before=JSON.stringify(f.state);
  f.viewer.update(f.state);await tick();const original=f.frame.src,poster=f.document.querySelector('#sim-poster').src;
  f.visibility(true);assert.equal(f.frame.hasAttribute('src'),false);assert.equal(f.document.querySelector('#sim-poster').src,poster);
  f.context.state={...f.state,session_id:'new-session',paused:false};
  for(let n=0;n<5;n++){f.viewer.update(f.context.state);f.viewer.retry();}
  assert.equal(f.calls.length,1);assert.equal(f.frame.hasAttribute('src'),false);
  f.visibility(false);await tick();assert.equal(f.calls.length,2);assert.notEqual(f.frame.src,original);
  f.viewer.update(f.context.state);await tick();assert.equal(f.calls.length,2);
  assert.equal(JSON.stringify(f.state),before);assert.equal(f.context.state.paused,false);
  assert.ok(f.calls.every(([url,options])=>url==='/api/frame.jpg'&&!options.method));f.viewer.dispose();
});

test('visibility suspension cancels pending image work and reconnect timers without late-frame resurrection',async()=>{
  const pending=deferred(),f=await visibilityFixture({fetchFrame:()=>pending.promise});
  f.viewer.update(f.state);const signal=f.calls[0][1].signal,lateLoad=f.frame.onload;
  f.frame.onerror();f.visibility(true);assert.equal(signal.aborted,true);
  pending.resolve(jpeg());f.frame.naturalWidth=640;f.frame.naturalHeight=480;lateLoad();await new Promise(resolve=>setTimeout(resolve,15));
  assert.equal(f.frame.hasAttribute('src'),false);assert.equal(f.calls.length,1);assert.equal(f.document.querySelector('#sim-poster').hidden,true);
  f.viewer.dispose();
});

test('initially hidden and unconfirmed visible states do not open image requests or poll state themselves',async()=>{
  const f=await visibilityFixture();f.visibility(true);f.viewer.update(f.state);f.viewer.retry();assert.equal(f.calls.length,0);
  f.context.connected=false;f.visibility(false);assert.equal(f.calls.length,0);
  f.context.connected=true;f.context.state={...f.state,ready:false};f.visibility(false);assert.equal(f.calls.length,0);
  f.context.state=f.state;f.visibility(false);await tick();assert.equal(f.calls.length,1);f.viewer.dispose();
});

test('silent zero-size terminal stream is detected on ready polls, one frame recovery stays single-flight and load restores live',async()=>{
  const recovery=deferred();let n=0;const f=fixture(async()=>++n===1?jpeg():recovery.promise);
  try{
    f.viewer.update(f.state);await tick();Object.assign(f.frame,{complete:false,naturalWidth:960,naturalHeight:640});f.frame.onload();
    const oldSrc=f.frame.src;Object.assign(f.frame,{complete:true,naturalWidth:0,naturalHeight:0});
    for(let i=0;i<8;i++)f.viewer.update(f.state);
    assert.equal(f.calls.length,2,'repeat state reads share the in-flight JPEG recovery');
    assert.equal(f.viewer.status().mode,'cached');assert.match(f.viewer.status().error,/已失效/);assert.equal(f.frame.style.opacity,'0');
    assert.equal(f.frame.src,oldSrc,'no synchronous reconnect storm');
    recovery.resolve(jpeg());await tick();Object.assign(f.frame,{complete:false,naturalWidth:960,naturalHeight:640});f.frame.onload();
    assert.deepEqual(f.viewer.status(),{visible:true,mode:'live',error:''});assert.equal(f.frame.style.opacity,'1');
    for(let i=0;i<8;i++)f.viewer.update(f.state);assert.equal(f.calls.length,2);
  }finally{f.viewer.dispose();}
});

test('silent failure without a usable poster stays visibly erroneous and uses the existing automatic image reconnect',async()=>{
  const f=fixture(async()=>({ok:false,status:502,json:async()=>({detail:'native JPEG unavailable'})}),undefined,{reconnectMs:5});
  try{
    f.viewer.update(f.state);await tick();Object.assign(f.frame,{naturalWidth:960,naturalHeight:640});f.frame.onload();const oldSrc=f.frame.src;
    Object.assign(f.frame,{complete:true,naturalWidth:0,naturalHeight:0});f.viewer.update(f.state);await tick();
    assert.equal(f.viewer.status().visible,false);assert.equal(f.viewer.status().mode,'error');assert.match(f.viewer.status().error,/502|未收到有效图像/);
    await new Promise(resolve=>setTimeout(resolve,15));assert.notEqual(f.frame.src,oldSrc);
    Object.assign(f.frame,{complete:false,naturalWidth:960,naturalHeight:640});f.frame.onload();assert.equal(f.viewer.status().mode,'live');assert.equal(f.viewer.status().error,'');
    assert.ok(f.calls.every(([url,o])=>url==='/api/frame.jpg'&&!o.method));
  }finally{f.viewer.dispose();}
});

for(const unavailable of [{ready:false},{ready:true,backend_switching:true}])test(`unavailable/switching cancels recovery and ignores old stream callbacks: ${JSON.stringify(unavailable)}`,async()=>{
  const f=fixture(undefined,undefined,{reconnectMs:5});
  try{
    f.viewer.update(f.state);await tick();Object.assign(f.frame,{naturalWidth:960,naturalHeight:640});f.frame.onload();const lateLoad=f.frame.onload,lateError=f.frame.onerror;
    Object.assign(f.frame,{complete:true,naturalWidth:0,naturalHeight:0});f.viewer.update(f.state);
    f.viewer.update({...f.state,...unavailable});const count=f.calls.length;f.viewer.retry();lateLoad();lateError();await new Promise(r=>setTimeout(r,15));
    assert.equal(f.calls.length,count);assert.equal(f.frame.hasAttribute('src'),false);assert.notEqual(f.viewer.status().mode,'live');
    f.viewer.update({...f.state,session_id:'next'});await tick();const src=f.frame.src;Object.assign(f.frame,{naturalWidth:960,naturalHeight:640});lateLoad();lateError();
    assert.notEqual(f.viewer.status().mode,'live');assert.equal(f.frame.src,src);
    f.frame.onload();assert.equal(f.viewer.status().mode,'live');
  }finally{f.viewer.dispose();}
});

test('predecoded Blob is not a visible poster until the actual poster element has valid dimensions',async()=>{
  const f=fixture();const poster=f.document.querySelector('#sim-poster');
  Object.defineProperty(poster,'src',{configurable:true,get(){return this.getAttribute('src')||'';},set(url){this.setAttribute('src',url);}});
  try{f.viewer.update(f.state);await tick();assert.equal(f.viewer.status().visible,false);poster.onload();assert.equal(f.viewer.status().visible,false);
    Object.assign(poster,{naturalWidth:640,naturalHeight:426});poster.onload();assert.equal(f.viewer.status().mode,'cached');
    Object.assign(poster,{complete:true,naturalWidth:0,naturalHeight:0});poster.onerror();assert.equal(f.viewer.status().visible,false);assert.match(f.viewer.status().error,/缓存图像/);
  }finally{f.viewer.dispose();}
});
